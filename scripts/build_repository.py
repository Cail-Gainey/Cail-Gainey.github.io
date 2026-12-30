"""从账号仓库的累计包池生成多项目 Sileo 软件源。"""
import argparse
import bz2
from datetime import datetime, timezone
from email.utils import format_datetime
import gzip
import hashlib
from html import escape
from pathlib import Path
import shutil
from string import Template
import subprocess
from urllib.parse import quote

from package_metadata import SCHEMES, scan_pool, validate_base_url, version_at_least


def build_repository(root, output, base_url):
    """Args: root (Path): 仓库目录；output (Path): 空输出目录；base_url (str): HTTPS 地址。Returns: None: 输出完整站点及两套索引。"""
    if output.is_symlink() or (output.exists() and (not output.is_dir() or any(output.iterdir()))):
        raise ValueError("输出目录必须不存在或为空，不覆盖既有文件")
    packages = scan_pool(root)
    latest = {}
    for item in packages:
        fields = item["fields"]
        key = fields["Package"], fields["Architecture"]
        if key not in latest or version_at_least(fields["Version"], latest[key]["fields"]["Version"]):
            latest[key] = item
    output.mkdir(parents=True, exist_ok=True)
    (output / ".nojekyll").touch()
    for source, target in (("repository/icon.png", "icon.png"), ("repository/style.css", "style.css"), ("LICENSE", "LICENSE")):
        shutil.copyfile(root / source, output / target)
    home_template = Template((root / "repository/index.html").read_text())
    detail_template = Template((root / "repository/package.html").read_text())
    date = format_datetime(datetime.now(timezone.utc), usegmt=True)
    home = {"package_count": len(latest)}
    for scheme, architecture in SCHEMES.items():
        destination = output / scheme
        destination.mkdir()
        shutil.copyfile(root / "repository/icon.png", destination / "CydiaIcon.png")
        for item in packages:
            if item["scheme"] != scheme:
                continue
            fields = item["fields"]
            target = destination / "debs" / item["slug"] / fields["Version"] / item["path"].name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item["path"], target)
        stanzas, cards = [], []
        source_url = f"{base_url}/{scheme}/"
        for key, item in sorted(latest.items()):
            if item["scheme"] != scheme:
                continue
            fields = dict(item["fields"])
            package, version = fields["Package"], fields["Version"]
            relative = f"debs/{item['slug']}/{version}/{item['path'].name}"
            detail_relative = f"depictions/{quote(package, safe='')}.html"
            data = item["path"].read_bytes()
            fields.update(Filename="./" + relative, Size=str(len(data)), MD5sum=hashlib.md5(data).hexdigest(),
                          SHA1=hashlib.sha1(data).hexdigest(), SHA256=item["sha256"],
                          Depiction=source_url + detail_relative)
            fields.setdefault("Icon", base_url + "/icon.png")
            stanzas.append("\n".join(f"{name}: {value}" for name, value in fields.items()) + "\n\n")
            title = fields.get("Name", package)
            cards.append(f'<li><a href="{detail_relative}">{escape(title)}</a> <span>{escape(version)}</span></li>')
            detail = destination / detail_relative
            detail.parent.mkdir(exist_ok=True)
            detail.write_text(detail_template.substitute(
                title=escape(title), package=escape(package), version=escape(version), scheme=escape(scheme),
                description=escape(fields.get("Description", "")), architecture=architecture,
                project=escape(item["project"]), project_url="https://github.com/" + quote(item["project"], safe="/"),
                package_url="../" + quote(relative, safe="/"), source_url=escape(source_url, quote=True)))
        index = "".join(stanzas).encode()
        indexes = {"Packages": index, "Packages.gz": gzip.compress(index, mtime=0), "Packages.bz2": bz2.compress(index)}
        # Sileo 在 flat 源中也强制检查 Components；缺少该字段会直接丢弃 Release。
        release = ["Origin: Cail-Gainey", f"Label: Cail-Gainey {scheme}", "Suite: stable", f"Codename: {scheme}", "Components: main",
                   f"Architectures: {architecture}", f"Date: {date}", f"Description: Cail-Gainey packages for {scheme}"]
        for label, algorithm in (("MD5Sum", "md5"), ("SHA1", "sha1"), ("SHA256", "sha256"), ("SHA512", "sha512")):
            release.append(label + ":")
            for name, payload in indexes.items():
                release.append(f" {hashlib.new(algorithm, payload).hexdigest()} {len(payload)} {name}")
        for name, payload in indexes.items():
            (destination / name).write_bytes(payload)
        (destination / "Release").write_text("\n".join(release) + "\n")
        links = "\n".join(cards) or "<li>暂无已发布的软件包。</li>"
        (destination / "index.html").write_text(
            '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>Cail-Gainey · {scheme}</title><link rel="stylesheet" href="../style.css"><main><a href="../">← 选择越狱环境</a>'
            f'<h1>{scheme} 软件源</h1><a class="button" href="sileo://source/{escape(source_url, quote=True)}">添加到 Sileo</a>'
            f'<p><code>{escape(source_url)}</code></p><ul>{links}</ul></main></html>')
        home[scheme + "_url"] = escape(source_url, quote=True)
    (output / "index.html").write_text(home_template.substitute(home))


def main():
    """Args: 无。Returns: None: 校验参数并生成账号软件源。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--base-url", required=True)
    args = parser.parse_args()
    try:
        build_repository(Path(__file__).resolve().parents[1], args.output_dir, validate_base_url(args.base_url))
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"生成源失败：{error}\n")
    print(f"PASS: account Sileo repository: {args.output_dir.resolve()}")


if __name__ == "__main__":
    main()
