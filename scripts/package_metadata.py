"""共享安装包、目录与 Debian 元数据校验。"""
import hashlib
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit

SCHEMES = {"rootless": "iphoneos-arm64", "roothide": "iphoneos-arm64e"}


def parse_fields(text):
    """Args: text (str): 单段 Debian 控制信息。Returns: dict: 保留续行的控制字段。"""
    fields = {}
    current = None
    for line in text.splitlines():
        if line.startswith((" ", "\t")) and current:
            fields[current] += "\n" + line
            continue
        key, separator, value = line.partition(":")
        if not separator or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", key) or key in fields:
            raise ValueError("无效或重复的 Debian 控制字段")
        current = key
        fields[key] = value.lstrip()
    return fields


def validate_project(project):
    """Args: project (str): GitHub owner/repo。Returns: str: 安全的小写项目目录。"""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9][A-Za-z0-9_.-]*", project):
        raise ValueError("项目必须为安全的 owner/repo 名称")
    return project.split("/", 1)[1].lower()


def validate_base_url(value):
    """Args: value (str): 公开站点地址。Returns: str: 已验证的 HTTPS 根地址。"""
    url = urlsplit(value)
    if (url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment
            or re.search(r"\s", value) or "%" in url.path or any(part in (".", "..") for part in url.path.split("/"))):
        raise ValueError("站点地址必须为无凭据、查询参数及路径跳转的 HTTPS 地址")
    return value.rstrip("/")


def read_package(path):
    """Args: path (Path): 带环境后缀的 deb。Returns: dict: 文件、控制字段、方案和摘要。"""
    if path.is_symlink() or not path.is_file() or any(parent.is_symlink() for parent in path.parents):
        raise ValueError(f"安装包必须为无符号链接的普通文件：{path}")
    fields = parse_fields(subprocess.check_output(["dpkg-deb", "--field", str(path)], text=True))
    package, version, architecture = (fields.get(name, "") for name in ("Package", "Version", "Architecture"))
    if not re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", package) or not re.fullmatch(r"[0-9][A-Za-z0-9.+~:-]*", version):
        raise ValueError(f"不安全的包标识或版本：{path}")
    scheme = next((key for key, value in SCHEMES.items() if value == architecture), None)
    if not scheme or path.name != f"{package}_{version}_{architecture}_{scheme}.deb":
        raise ValueError(f"文件名后缀、包标识、版本与架构不一致：{path.name}")
    data = path.read_bytes()
    return {"path": path, "fields": fields, "scheme": scheme, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}


def read_incoming(directory, project, version):
    """Args: directory (Path): 下载目录；project (str): 项目；version (str): Release 版本。Returns: list: 已核对的非重复包。"""
    validate_project(project)
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("输入必须为普通目录")
    packages, identities = [], {}
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"输入目录包含符号链接：{path}")
        if path.suffix != ".deb":
            continue
        item = read_package(path)
        fields = item["fields"]
        if fields["Version"] != version:
            raise ValueError(f"安装包版本与发布不符：{path.name}")
        identity = (fields["Package"], fields["Architecture"], fields["Version"])
        if identity in identities:
            raise ValueError(f"重复包身份：{identity}")
        identities[identity] = item["sha256"]
        packages.append(item)
    if not packages:
        raise ValueError("输入目录没有 deb")
    return packages


def scan_pool(root):
    """Args: root (Path): 账号仓库根目录。Returns: list: 全部项目及历史包，拒绝归属或内容冲突。"""
    pool = root / "pool"
    if pool.is_symlink():
        raise ValueError("pool 不能为符号链接")
    if not pool.exists():
        return []
    packages, owners, identities = [], {}, {}
    for path in pool.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"pool 含符号链接：{path}")
    for project_dir in sorted(pool.iterdir()):
        if not project_dir.is_dir():
            raise ValueError(f"pool 只允许项目目录：{project_dir}")
        metadata = json.loads((project_dir / "project.json").read_text())
        project = metadata["project"]
        if validate_project(project) != project_dir.name:
            raise ValueError(f"项目目录与身份不匹配：{project_dir}")
        for path in sorted(project_dir.rglob("*.deb")):
            relative = path.relative_to(project_dir)
            if len(relative.parts) != 3:
                raise ValueError(f"安装包必须位于 scheme/version 目录：{path}")
            item = read_package(path)
            fields = item["fields"]
            if relative.parts[:2] != (item["scheme"], fields["Version"]):
                raise ValueError(f"安装包目录与元数据不一致：{path}")
            owner = owners.setdefault(fields["Package"], project.lower())
            if owner != project.lower():
                raise ValueError(f"包标识被不同项目占用：{fields['Package']}")
            identity = (fields["Package"], fields["Architecture"], fields["Version"])
            if identity in identities and identities[identity] != item["sha256"]:
                raise ValueError(f"相同包版本内容冲突：{identity}")
            if identity in identities:
                raise ValueError(f"重复包身份：{identity}")
            identities[identity] = item["sha256"]
            item.update(project=project, slug=project_dir.name)
            packages.append(item)
    return packages


def version_at_least(left, right):
    """Args: left (str): 待比较版本；right (str): 最低版本。Returns: bool: 按 Debian 版本规则比较。"""
    result = subprocess.run(["dpkg", "--compare-versions", left, "ge", right], capture_output=True)
    if result.returncode not in (0, 1):
        raise ValueError("Debian 版本比较失败")
    return result.returncode == 0
