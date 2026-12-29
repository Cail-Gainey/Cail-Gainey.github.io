"""将单个项目的 Release 包原子追加到账号包池，保留其他项目及历史版本。"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from package_metadata import read_incoming, scan_pool, validate_project


def sync_project(root, project, version, incoming, branch):
    """Args: root (Path): 干净账号检出；project (str): 来源；version (str): 版本；incoming (Path): 包目录；branch (str): 目标分支。Returns: str: 已推送的提交 SHA。"""
    slug = validate_project(project)
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=root):
        raise ValueError("账号仓库工作区不干净，拒绝同步")
    subprocess.run(["git", "check-ref-format", "--branch", branch], check=True, capture_output=True)
    packages = read_incoming(incoming, project, version)
    remote = subprocess.check_output(["git", "remote", "get-url", "origin"], cwd=root, text=True).strip()
    environment = os.environ.copy()
    ssh = subprocess.run(["git", "config", "--get", "core.sshCommand"], cwd=root, capture_output=True, text=True)
    if ssh.returncode == 0 and ssh.stdout.strip():
        # checkout 的临时 deploy key 仅通过进程环境继承，不输出或写入仓库。
        environment["GIT_SSH_COMMAND"] = ssh.stdout.strip()
    with tempfile.TemporaryDirectory(prefix="sileo-sync-") as temporary:
        work = Path(temporary).resolve() / "repository"
        # 独立临时克隆可丢弃未推送的重放提交，不触碰调用者的分支或工作区。
        subprocess.run(["git", "clone", "--quiet", "--branch", branch, "--single-branch", remote, str(work)], check=True, env=environment)
        subprocess.run(["git", "config", "user.name", "github-actions[bot]"], cwd=work, check=True)
        subprocess.run(["git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com"], cwd=work, check=True)
        for attempt in range(5):
            if attempt:
                subprocess.run(["git", "fetch", "--quiet", "origin", branch], cwd=work, check=True, env=environment)
                subprocess.run(["git", "reset", "--hard", f"origin/{branch}"], cwd=work, check=True, capture_output=True)
            existing = scan_pool(work)
            owners = {item["fields"]["Package"]: item["project"].lower() for item in existing}
            identities = {(item["fields"]["Package"], item["fields"]["Architecture"], item["fields"]["Version"]): item for item in existing}
            project_dir = work / "pool" / slug
            manifest = project_dir / "project.json"
            if manifest.exists() and json.loads(manifest.read_text())["project"].lower() != project.lower():
                raise ValueError("相同项目目录已属于另一个来源仓库")
            # 先校验整个事务，防止失败后形成半个版本。
            for item in packages:
                fields = item["fields"]
                if fields["Package"] in owners and owners[fields["Package"]] != project.lower():
                    raise ValueError(f"包标识已被其他项目占用：{fields['Package']}")
                identity = fields["Package"], fields["Architecture"], version
                if identity in identities and identities[identity]["sha256"] != item["sha256"]:
                    raise ValueError(f"已发布的相同包版本内容不同：{identity}")
            project_dir.mkdir(parents=True, exist_ok=True)
            if not manifest.exists():
                manifest.write_text(json.dumps({"project": project}, ensure_ascii=False, indent=2) + "\n")
            for item in packages:
                destination = project_dir / item["scheme"] / version / item["path"].name
                destination.parent.mkdir(parents=True, exist_ok=True)
                if not destination.exists():
                    shutil.copyfile(item["path"], destination)
            scan_pool(work)
            subprocess.run(["git", "add", "--", str(project_dir.relative_to(work))], cwd=work, check=True)
            changed = bool(subprocess.check_output(["git", "diff", "--cached", "--name-only"], cwd=work))
            message = f"feat(repo): 同步 {project} {version}" if changed else f"fix(repo): 重试部署 {project} {version}"
            subprocess.run(["git", "commit", "--allow-empty", "-m", message], cwd=work, check=True, capture_output=True)
            pushed = subprocess.run(["git", "push", "origin", f"HEAD:refs/heads/{branch}"], cwd=work, capture_output=True, text=True, env=environment)
            if pushed.returncode == 0:
                return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=work, text=True).strip()
            diagnostic = (pushed.stderr or pushed.stdout or f"git push exited {pushed.returncode}").strip()
            concurrent = bool(re.search(r"non-fast-forward|fetch[ -]first|cannot lock ref[^\n]*(?:but expected|reference already exists)",
                                        diagnostic, re.IGNORECASE))
            # 仅保留可用于诊断的 Git 文本，不泄露 checkout SSH 配置或凭据。
            ssh_command = environment.get("GIT_SSH_COMMAND", "")
            if ssh_command:
                diagnostic = diagnostic.replace(ssh_command, "[SSH command redacted]")
            for name in ("GH_TOKEN", "GITHUB_TOKEN", "SILEO_SOURCE_DEPLOY_KEY", "SOURCE_DEPLOY_KEY"):
                if environment.get(name):
                    diagnostic = diagnostic.replace(environment[name], "[credential redacted]")
            diagnostic = re.sub(r"-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----",
                                "[private key redacted]", diagnostic, flags=re.DOTALL)
            diagnostic = re.sub(r"(?im)^.*(?:core\.sshCommand|GIT_SSH_COMMAND).*$", "[SSH configuration redacted]", diagnostic)
            diagnostic = re.sub(r"(?i)([a-z][a-z0-9+.-]*://)[^\s/@]+@", r"\1[credentials redacted]@", diagnostic)
            diagnostic = re.sub(r"\b(?:gh[pousr]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+)\b", "[GitHub token redacted]", diagnostic)
            if not concurrent:
                raise ValueError(f"推送失败（不属于并发拒绝，不重试）：{diagnostic}")
            if attempt == 4:
                raise ValueError(f"并发推送重试耗尽，最后 Git 诊断：{diagnostic}")
            time.sleep(2)
    raise ValueError("同步未完成")


def main():
    """Args: 无。Returns: None: 读取 Release 下载目录并同步账号源仓库。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--branch", default="main")
    args = parser.parse_args()
    try:
        revision = sync_project(Path.cwd(), args.project, args.version, args.input_dir.absolute(), args.branch)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"同步失败：{error}\n")
    print(f"PASS: account package pool synchronized at {revision}")


if __name__ == "__main__":
    main()
