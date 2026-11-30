# 哔咔 PDF 下载器

通过本地网页搜索漫画名、Pica 数字号或详情链接，查看封面和页数，按分类浏览，也可以跨页多选下载。单本保存为数字编号命名的 PDF，多本打包为 ZIP。「下载历史」可以再次保存已有文件。

## 使用 Docker Compose 启动

在安装了 Docker Desktop 的电脑上，从项目目录执行下面的 PowerShell 命令。

```powershell
Copy-Item pica.env.example pica.local.env
notepad pica.local.env
```

在本机配置中填写客户端签名密钥 `PICA_SECRET_KEY`。选择网页登录时可以将账号和密码留空。使用「使用 Docker 账号」登录时填写 `PICA_ACCOUNT` 和 `PICA_PASSWORD`。签名配置说明见[上游项目](https://github.com/lx1169732264/pica_crawler)。

```powershell
docker compose up -d --build web
```

浏览器打开 [本地下载器](http://127.0.0.1:8765/)。修改本机配置后，运行 `docker compose up -d web` 应用新的配置。

## 文件与编号

PDF 写入 `comics_pdf/`，历史记录保存在 `data/`。已有 Pica 分享号的漫画使用分享号命名。未收录的漫画使用详情页显示的 29 位本地数字 ID，该编号可以粘贴回搜索框。

## 来源

下载逻辑基于 [lx1169732264/pica_crawler](https://github.com/lx1169732264/pica_crawler)。数字分享号索引取自 [bika-robot/picacg-database](https://github.com/bika-robot/picacg-database)，仅包含作品编号映射。分享号查询参考 [tonquer/picacg-qt](https://github.com/tonquer/picacg-qt)。
