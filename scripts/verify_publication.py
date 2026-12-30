"""核对公开源索引与安装包，等待 Pages 实际提供已同步版本。"""
import argparse
import hashlib
from pathlib import Path
import subprocess
import time
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from package_metadata import SCHEMES, parse_fields, read_incoming, validate_base_url, validate_project, version_at_least


def verify_once(base_url, project, packages):
    """Args: base_url (str): 站点；project (str): 来源项目；packages (list): 本次包。Returns: None: 核对公开索引与本次历史包，失败抛出异常。"""
    slug = validate_project(project)
    indexes = {}
    # 避免刚部署后 CDN 仍提供旧缓存；每轮使用同一查询标记。
    stamp = str(time.time_ns())
    for scheme, architecture in SCHEMES.items():
        source_url = f"{base_url}/{scheme}/"
        with urlopen(Request(source_url + "Release?verify=" + stamp, headers={"Cache-Control": "no-cache"}), timeout=20) as response:
            release = parse_fields(response.read().decode())
        if release.get("Architectures") != architecture:
            raise ValueError(f"{scheme} Release 架构不匹配")
        if release.get("Components") != "main":
            raise ValueError(f"{scheme} Release 缺少或包含错误的 Components，Sileo 无法读取插件列表")
        checksums = {}
        for line in release.get("SHA256", "").splitlines():
            if line.strip():
                digest, size, name = line.split()
                checksums[name] = digest, int(size)
        if "Packages" not in checksums:
            raise ValueError(f"{scheme} Release 缺少 Packages SHA256")
        with urlopen(Request(source_url + "Packages?verify=" + stamp, headers={"Cache-Control": "no-cache"}), timeout=20) as response:
            index = response.read()
        digest, size = checksums["Packages"]
        if hashlib.sha256(index).hexdigest() != digest or len(index) != size:
            raise ValueError(f"{scheme} 索引摘要或大小不匹配")
        entries = [parse_fields(stanza) for stanza in index.decode().strip().split("\n\n") if stanza]
        indexes[scheme] = {(entry["Package"], entry["Architecture"]): entry for entry in entries}
    for item in packages:
        fields, scheme = item["fields"], item["scheme"]
        identity = fields["Package"], fields["Architecture"]
        entry = indexes[scheme].get(identity)
        if not entry or not version_at_least(entry["Version"], fields["Version"]):
            raise ValueError(f"公开索引尚未包含 {identity} 的本版本或更新版本")
        filename = entry.get("Filename", "")
        if not filename.startswith(f"./debs/{slug}/") or any(part in ("..", "") for part in filename[2:].split("/")) or "?" in filename or "#" in filename:
            raise ValueError("公开索引的包路径不属于本项目")
        with urlopen(Request(base_url + "/" + scheme + "/" + quote(filename[2:], safe="/") + "?verify=" + stamp,
                             headers={"Cache-Control": "no-cache"}), timeout=30) as response:
            current_package = response.read()
        if hashlib.sha256(current_package).hexdigest() != entry.get("SHA256") or str(len(current_package)) != entry.get("Size"):
            raise ValueError("当前索引的安装包下载摘要或大小不一致")
        relative = f"{scheme}/debs/{slug}/{fields['Version']}/{item['path'].name}"
        with urlopen(Request(base_url + "/" + quote(relative, safe="/") + "?verify=" + stamp,
                             headers={"Cache-Control": "no-cache"}), timeout=30) as response:
            package = response.read()
        if hashlib.sha256(package).hexdigest() != item["sha256"] or len(package) != item["size"]:
            raise ValueError(f"公开安装包与 Release 原始资产不一致：{item['path'].name}")
        if entry["Version"] == fields["Version"] and (entry.get("SHA256") != item["sha256"] or entry.get("Size") != str(item["size"])):
            raise ValueError("当前索引中的安装包摘要与原始资产不一致")


def main():
    """Args: 无。Returns: None: 有界等待公开索引及包内容一致。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()
    try:
        if not 1 <= args.timeout <= 1800:
            raise ValueError("等待时间必须为 1 至 1800 秒")
        base = validate_base_url(args.base_url)
        packages = read_incoming(args.input_dir.absolute(), args.project, args.version)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"输入无效：{error}\n")
    deadline = time.monotonic() + args.timeout
    while True:
        try:
            verify_once(base, args.project, packages)
            print(f"PASS: published Sileo source contains {args.project} {args.version} and matching package bytes")
            return
        except (OSError, ValueError, KeyError, URLError) as error:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                parser.exit(1, f"源发布验证超时：{error}\n")
            print(f"Waiting for Pages: {error}", flush=True)
            time.sleep(min(15, remaining))


if __name__ == "__main__":
    main()
