# Cail-Gainey 软件源

账号统一 Sileo 源。不同项目共享以下地址，添加一次即可获取后续项目的软件包：

| 环境 | 地址 |
| --- | --- |
| rootless | https://cail-gainey.github.io/rootless/ |
| RootHide | https://cail-gainey.github.io/roothide/ |

首页：https://cail-gainey.github.io/ 。安装包文件名带 `_rootless.deb` 或 `_roothide.deb` 后缀，方便识别越狱环境。

## 发布与存储

两套 flat 源的 `Release` 均包含 `Components: main`。Sileo 及 RootHide 分支会检查此字段；仅下载成功或校验和正确不足以证明插件可显示。公开发布验收同时检查该字段与架构。

项目先发布公开 GitHub Release，再调用本仓库的 `sync-project.yml`，传入 `project`、`tag`、`version` 和目标仓库专用 `source_deploy_key`。同步脚本保留其他项目及历史包，每个项目发布的包以一个提交追加到包池：

```text
pool/<项目仓库名小写>/project.json
pool/<项目仓库名小写>/<rootless|roothide>/<版本>/*.deb
```

文件名必须为 `<Package>_<Version>_<Architecture>_<环境>.deb`，对应架构为 `iphoneos-arm64` 与 `iphoneos-arm64e`。相同包标识不得归属多个项目；相同包、架构、版本的内容不能变化。旧版本可追加到历史目录，索引始终按 Debian 版本规则选择最新包。

共享仓库收到同步提交后，Pages 工作流从最新 `main` 扫描整个累计包池，生成并部署站点。公开校验核对两个索引、Release SHA256 和本次安装包内容；仅推送成功不算源上线。已公开且校验通过的包会直接跳过同步；相同包仍未上线时，创建明确的部署重试提交，恢复先前失败的 Pages 运行。

## 本地生成

需要 Python 3、`dpkg`、`dpkg-deb`，以及 Git（同步时需要）。无需额外 Python 包。

```sh
python3 scripts/build_repository.py --output-dir site --base-url https://cail-gainey.github.io
```

输出必须为空目录。空包池也会生成首页和两套合法空索引。生成内容包含 `Release`、`Packages`、gzip/bzip2 索引、历史 deb、独立包详情页与软件源图标；索引包含真实大小及摘要。当前采用 HTTPS 与索引校验，不配置 GPG 签名。

同步与发布验证由 CI 调用，也可在干净的账号仓库检出中执行：

```sh
python3 scripts/sync_project.py --project Cail-Gainey/BetteriOS --version 1.0.0 --input-dir /absolute/path/to/release-assets --branch main
python3 scripts/verify_publication.py --project Cail-Gainey/BetteriOS --version 1.0.0 --input-dir /absolute/path/to/release-assets --base-url https://cail-gainey.github.io --timeout 600
```

同步操作只允许普通 fast-forward 推送，遇到并发更新会重新取得远程快照并有限重试，不覆盖其他项目。调用者工作区必须干净，暂存与重放在独立临时克隆中完成。

## 接入后续项目

使用具有两个仓库管理权限的本地 `gh` 登录后，在本仓库执行：

```sh
python3 scripts/connect_project.py --project Cail-Gainey/OtherProject
```

命令自动注册账号源仓库的专用 deploy key，并将私钥存入项目的 `SILEO_SOURCE_DEPLOY_KEY` Actions Secret，不需要另行提供 PAT。

项目工作流应在公开 Release 后调用统一同步流程：

```yaml
sync-source:
  needs: publish
  permissions:
    contents: read
  uses: Cail-Gainey/Cail-Gainey.github.io/.github/workflows/sync-project.yml@main
  with:
    project: ${{ github.repository }}
    tag: ${{ github.ref_name }}
    version: 1.0.0
  secrets:
    source_deploy_key: ${{ secrets.SILEO_SOURCE_DEPLOY_KEY }}
```

`version` 应取项目已校验的实际版本，所有 Release deb 都应符合文件名与架构约定。只增加新项目的包与配置，共享源地址保持不变。

## 权限和许可证

各项目使用独立的目标仓库 deploy key；私钥只存 GitHub Actions Secret，勿提交到仓库。账号仓库负责 Pages 部署，项目自身令牌仅负责本项目 Release。

[LICENSE](LICENSE) 适用于本仓库的源工具与页面。各软件包的许可证、支持范围和使用说明以其来源项目及包内声明为准。
