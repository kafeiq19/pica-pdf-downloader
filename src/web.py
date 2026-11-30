import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from tempfile import TemporaryFile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from requests import HTTPError, RequestException

from client import Pica
from pdf_history import history_page, import_existing, record
from pica_ids import number_for, resolve_number, stored_pdf


PORT = 8765
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}", f"[::1]:{PORT}"}
PDF_ROOT = Path("comics_pdf").resolve()
INDEX = Path(__file__).with_name("web.html")
COMIC_ID = re.compile(r"[a-f0-9]{24}", re.IGNORECASE)
JOB_LOCK = Lock()
IDLE_JOB = {"state": "idle", "id": None, "title": "", "files": [], "message": ""}
JOB = IDLE_JOB.copy()
JOB_OWNER = None
LOGIN_LOCK = Lock()
SESSION = None


class Problem(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def comic_id(value):
    value = value.strip()
    numeric = re.fullmatch(r"(?:pica\s*)?([0-9]+)", value, re.I)
    if numeric:
        try:
            resolved = resolve_number(numeric[1])
        except (RequestException, ValueError) as error:
            raise Problem("本地索引未收录这个分享号，在线查询暂时不可用。", 503) from error
        if not resolved:
            raise Problem("未找到这个数字编号。", 404)
        return resolved
    if COMIC_ID.fullmatch(value):
        return value.lower()
    if value.startswith(("http://", "https://")) or ("/" in value and "." in value.split("/")[0]):
        parts = urlsplit(value if "://" in value else f"https://{value}")
        query = parse_qs(parts.query)
        candidates = [query.get(key, [""])[0] for key in ("cid", "id", "comicId")]
        candidates.extend(reversed(parts.path.split("/")))
        for candidate in candidates:
            if COMIC_ID.fullmatch(candidate):
                return candidate.lower()
            if re.fullmatch(r"(?:pica)?[0-9]+", candidate, re.I):
                return comic_id(candidate)
        raise Problem("链接里没有找到漫画 ID。请使用漫画详情链接。")
    return None


def pica_call(operation):
    global SESSION
    with LOGIN_LOCK:
        if SESSION is None:
            raise Problem("请先登录哔咔。", 401)
        try:
            result = operation(SESSION)
            if result.get("code") != 401:
                return result
        except HTTPError as error:
            if error.response is None or error.response.status_code != 401:
                raise
        SESSION = None
        raise Problem("登录已过期，请重新登录。", 401)


def lookup(cid):
    result = pica_call(lambda client: client.comic_info(cid))
    comic = (result.get("data") or {}).get("comic")
    if not comic:
        raise Problem("没有找到这部漫画，请检查 ID 或链接。", 404)
    return comic


def thumbnail(item):
    thumb = item.get("thumb") or {}
    server, path = thumb.get("fileServer") or "", thumb.get("path") or ""
    if server.startswith("https://") and path:
        return f"{server.rstrip('/')}/static/{quote(path, safe='/')}"
    return None


def summary(comic):
    number = number_for(comic["_id"])
    return {
        "id": number,
        "number": number,
        "title": comic.get("title") or "未命名漫画",
        "author": comic.get("author") or "",
        "pages": comic.get("pagesCount"),
        "chapters": comic.get("epsCount"),
        "cover": thumbnail(comic),
    }


def pdf_files(comic):
    cid = comic["_id"]
    if COMIC_ID.fullmatch(cid):
        path = stored_pdf(PDF_ROOT, cid)
        if path:
            name = number_for(cid) + ".pdf"
            return [{"name": name, "url": "/pdf?" + urlencode({"file": path.name, "as": name})}]
    return []


def run_download(comic, token):
    state, message = "failed", "下载未完成，可查看 Docker 日志后重试。"
    env = os.environ | {
        "SPECIFIC_COMICS_IDS": comic["_id"],
        "DOWNLOAD_FAVOURITE_COMICS": "False",
        "DOWNLOAD_RANKED_COMICS": "False",
        "EXPORT_PDF": "True",
        "EXPORT_CBZ": "False",
        "PICA_WEB_DOWNLOAD": "1",
        "PICA_SESSION_TOKEN": token,
    }
    try:
        with subprocess.Popen(
            [sys.executable, "./src/docker_job.py"], env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace",
        ) as process:
            for line in process.stdout:
                print(line, end="", flush=True)
                if line.startswith(("下载第 ", "Starting PDF", "downloading:")):
                    with JOB_LOCK:
                        JOB["message"] = (line.strip() if line.startswith("下载第 ") else
                                          "正在生成 PDF…" if line.startswith("Starting PDF") else "正在获取漫画页面…")
            status = process.wait()
        files = pdf_files(comic)
        if status == 75:
            message = "已有下载任务正在使用下载器，完成后可以重试。"
        elif status == 0 and files:
            state, message = "done", "PDF 已就绪"
    except (OSError, ValueError):
        files = []
    return state, message, files


def run_selection(ids, token, batch):
    completed, failures = [], []
    message = ""
    files = []
    for index, cid in enumerate(ids, 1):
        with JOB_LOCK:
            JOB.update(position=index, message="正在准备 PDF…")
            if batch:
                JOB["title"] = f"第 {index} / {len(ids)} 本 · {number_for(cid)}"
        try:
            files = pdf_files({"_id": cid})
            if not files:
                state, message, files = run_download({"_id": cid}, token)
                if state != "done":
                    failures.append(cid)
                    continue
            record(cid)
            completed.append(cid)
        except Exception:
            import logging
            logging.exception("Could not complete PDF %s", cid)
            failures.append(cid)
    if batch:
        files = [{"name": "漫画PDF.zip", "url": "/batch.zip?" + urlencode({"ids": ",".join(map(number_for, completed))})}] if completed else []
        message = f"已完成 {len(completed)} / {len(ids)} 本"
    elif completed:
        message = "PDF 已就绪"
    with JOB_LOCK:
        JOB.update(state="done" if completed else "failed", message=message or "下载失败，请重试。",
                   title="批量下载" if batch else JOB["title"], files=files if completed else [], failed=[number_for(cid) for cid in failures])


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, content, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(content)

    def json_reply(self, payload, status=200):
        self.reply(status, json.dumps(payload, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def permitted(self):
        host = self.headers.get("Host")
        if host not in HOSTS or self.headers.get("Origin") not in (None, f"http://{host}"):
            self.json_reply({"error": "请通过本机地址访问。"}, 403)
            return False
        return True

    def do_GET(self):
        if not self.permitted():
            return
        parts = urlsplit(self.path)
        if parts.path == "/":
            self.reply(200, INDEX.read_bytes(), "text/html; charset=utf-8")
        elif parts.path == "/api/session":
            self.json_reply(self.session_info())
        elif parts.path in ("/api/history", "/batch.zip"):
            if not self.session_info()["signedIn"]:
                self.json_reply({"error": "请先登录哔咔。"}, 401)
                return
            params = parse_qs(parts.query)
            if parts.path == "/api/history":
                try:
                    page = self.page_number({"page": params.get("page", [1])[0]})
                except (ValueError, Problem):
                    self.json_reply({"error": "页码无效。"}, 400)
                    return
                self.json_reply(history_page(page))
            else:
                self.send_archive(params.get("ids", [""])[0].split(","))
        elif parts.path == "/api/job":
            with LOGIN_LOCK, JOB_LOCK:
                job = JOB.copy() if SESSION is not None and JOB_OWNER is SESSION else IDLE_JOB
            self.json_reply(job)
        elif parts.path == "/pdf":
            with LOGIN_LOCK:
                if SESSION is None:
                    self.send_error(401)
                    return
            name = parse_qs(parts.query).get("file", [""])[0]
            path = (PDF_ROOT / name).resolve()
            if not path.is_relative_to(PDF_ROOT) or path.suffix.lower() != ".pdf" or not path.is_file():
                self.send_error(404)
                return
            with path.open("rb") as pdf:
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Content-Length", str(os.fstat(pdf.fileno()).st_size))
                label = parse_qs(parts.query).get("as", [""])[0]
                if not re.fullmatch(r"[0-9]+(?:-[0-9]+)?\.pdf", label):
                    label = number_for(path.stem) + ".pdf" if COMIC_ID.fullmatch(path.stem) else path.name
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(label)}")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                shutil.copyfileobj(pdf, self.wfile)
        else:
            self.send_error(404)

    def send_archive(self, ids):
        if len(ids) > 200:
            self.send_error(400)
            return
        ids = [cid if COMIC_ID.fullmatch(cid) else resolve_number(cid, online=False) for cid in ids]
        if not all(ids):
            self.send_error(404)
            return
        paths = [(stored_pdf(PDF_ROOT, cid), number_for(cid) + ".pdf") for cid in dict.fromkeys(ids)]
        if not all(path for path, _ in paths):
            self.send_error(404)
            return
        with TemporaryFile() as output:
            with zipfile.ZipFile(output, "w") as archive:
                for path, name in paths:
                    archive.write(path, name)
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(output.tell()))
            self.send_header("Content-Disposition", "attachment; filename=pica-pdfs.zip")
            self.end_headers()
            output.seek(0)
            shutil.copyfileobj(output, self.wfile)

    def do_POST(self):
        if not self.permitted():
            return
        try:
            if self.headers.get_content_type() != "application/json":
                raise Problem("请求格式错误。", 415)
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 8192:
                raise Problem("请求大小超出限制。")
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise Problem("请求格式错误。")
            if self.path == "/api/search":
                self.search(body)
            elif self.path == "/api/download":
                self.download(body)
            elif self.path == "/api/login":
                self.login(body)
            elif self.path == "/api/logout":
                self.logout()
            elif self.path == "/api/categories":
                self.categories()
            elif self.path == "/api/category":
                self.category(body)
            else:
                self.json_reply({"error": "找不到这个接口。"}, 404)
        except Problem as error:
            self.json_reply({"error": str(error)}, error.status)
        except (RequestException, KeyError):
            self.json_reply({"error": "连接哔咔失败，请检查账号、网络或代理设置。"}, 502)
        except ValueError as error:
            message = "请检查哔咔账号、密码和签名配置。" if "Pica" in str(error) or "PICA_" in str(error) else "请求或服务返回的数据格式有误。"
            self.json_reply({"error": message}, 400)

    def search(self, body):
        if not self.session_info()["signedIn"]:
            raise Problem("请先登录哔咔。", 401)
        query = str(body.get("query") or "").strip()
        if not 0 < len(query) <= 1000:
            raise Problem("请输入漫画名、ID 或详情链接。")
        cid = comic_id(query)
        if cid:
            comic = lookup(cid)
            self.json_reply({"comic": summary(comic), "files": pdf_files(comic)})
            return
        page = self.page_number(body)
        found = pica_call(lambda client: client.search(query, page=page))
        self.results(found, page)

    @staticmethod
    def page_number(body):
        page = int(body.get("page") or 1)
        if not 1 <= page <= 10000:
            raise Problem("页码超出范围。")
        return page

    def results(self, found, page):
        self.json_reply({
            "results": [summary(comic) for comic in found["docs"]],
            "page": page, "pages": found.get("pages", 0), "total": found.get("total", 0),
        })

    @staticmethod
    def session_info():
        with LOGIN_LOCK:
            return {
                "signedIn": SESSION is not None,
                "configured": bool(os.environ.get("PICA_ACCOUNT") and os.environ.get("PICA_PASSWORD")),
            }

    def login(self, body):
        global SESSION
        client = Pica()
        try:
            if body.get("configured") is True:
                client.login()
            else:
                account, password = body.get("account"), body.get("password")
                if not isinstance(account, str) or not isinstance(password, str) or not account.strip() or not password:
                    raise Problem("请输入账号和密码。")
                client.login(account.strip(), password)
        except HTTPError as error:
            if error.response is None or error.response.status_code not in (400, 401, 403, 422):
                raise
            raise Problem("登录失败，请检查哔咔账号和密码。", 401) from error
        with LOGIN_LOCK:
            SESSION = client
        self.json_reply(self.session_info())

    def logout(self):
        global SESSION
        with LOGIN_LOCK:
            SESSION = None
        self.json_reply(self.session_info())

    def categories(self):
        def fetch(client):
            response = client.categories()
            response.raise_for_status()
            return response.json()

        data = pica_call(fetch)["data"]["categories"]
        self.json_reply({"categories": [
            {"name": item["title"], "cover": thumbnail(item)}
            for item in data
            if item.get("title") and item.get("active") is not False and not item.get("isWeb") and not item.get("link")
        ]})

    def category(self, body):
        category = str(body.get("category") or "").strip()
        if not 0 < len(category) <= 100:
            raise Problem("请输入有效的分类。")
        page = self.page_number(body)
        found = pica_call(lambda client: client.comics(block=category, page=page))
        self.results(found["data"]["comics"], page)

    def download(self, body):
        global JOB_OWNER
        batch = "ids" in body
        values = body.get("ids") if batch else [body.get("id")]
        if not isinstance(values, list) or not 1 <= len(values) <= 200:
            raise Problem("每批可选择 1 至 200 本漫画。")
        if not all(isinstance(cid, str) and re.fullmatch(r"(?:[0-9a-fA-F]{24}|[0-9]{1,29})", cid) for cid in values):
            raise Problem("漫画 ID 格式错误。")
        if not self.session_info()["signedIn"]:
            raise Problem("请先登录哔咔。", 401)
        ids = list(dict.fromkeys(comic_id(cid) for cid in values))
        with LOGIN_LOCK, JOB_LOCK:
            owner = SESSION
            if owner is None:
                raise Problem("请先登录哔咔。", 401)
            if JOB["state"] == "running":
                raise Problem("已有下载任务，请等待完成。", 409)
            JOB_OWNER = owner
            JOB.update(id=None if batch else values[0], title="批量下载" if batch else str(body.get("title") or number_for(ids[0])),
                       state="running", message="正在准备下载…", files=[], failed=[], batch=batch, position=0)
            started = JOB.copy()
            Thread(target=run_selection, args=(ids, owner.headers["authorization"], batch), daemon=True).start()
        self.json_reply(started, 202)


if __name__ == "__main__":
    import_existing()
    print(f"Pica PDF is listening on port {PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
