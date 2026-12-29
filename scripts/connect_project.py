"""为项目配置仅用于账号源同步的部署密钥，不保存明文私钥到仓库。"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile


def github_json(arguments):
    """Args: arguments (list): GitHub CLI 参数。Returns: object: 已解析的 API 响应。"""
    return json.loads(subprocess.check_output(["gh", *arguments], text=True))


def main():
    """Args: 无。Returns: None: 创建目标 deploy key 并加密保存项目 Actions Secret。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="账号下的 OWNER/REPOSITORY")
    parser.add_argument("--source-repo", default="Cail-Gainey/Cail-Gainey.github.io")
    args = parser.parse_args()
    if not all(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) for repo in (args.project, args.source_repo)):
        parser.error("仓库参数格式无效")
    if args.project.split("/")[0].lower() != args.source_repo.split("/")[0].lower():
        parser.error("项目必须属于账号源的同一账号")
    for repository in (args.project, args.source_repo):
        if not github_json(["api", f"repos/{repository}"]).get("permissions", {}).get("admin"):
            parser.error(f"当前 gh 账号缺少管理员权限：{repository}")
    title = "Sileo sync: " + args.project
    keys = github_json(["api", f"repos/{args.source_repo}/keys"])
    secrets = github_json(["secret", "list", "--repo", args.project, "--json", "name"])
    key_exists = any(key["title"] == title for key in keys)
    secret_exists = any(secret["name"] == "SILEO_SOURCE_DEPLOY_KEY" for secret in secrets)
    if key_exists and secret_exists:
        print(f"PASS: existing source connection for {args.project}")
        return
    if key_exists or secret_exists:
        parser.error("现有连接配置不完整，不自动覆盖已有密钥或 Secret")
    created_key = None
    with tempfile.TemporaryDirectory(prefix="sileo-deploy-key-") as temporary:
        private = Path(temporary) / "id_ed25519"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", title, "-f", str(private)], check=True)
        try:
            response = subprocess.check_output(["gh", "api", "--method", "POST", f"repos/{args.source_repo}/keys", "--input", "-"],
                input=json.dumps({"title": title, "key": private.with_suffix(".pub").read_text().strip(), "read_only": False}), text=True)
            created_key = json.loads(response)["id"]
            subprocess.run(["gh", "secret", "set", "SILEO_SOURCE_DEPLOY_KEY", "--repo", args.project],
                input=private.read_text(), text=True, check=True, capture_output=True)
        except BaseException:
            if created_key is not None:
                subprocess.run(["gh", "api", "--method", "DELETE", f"repos/{args.source_repo}/keys/{created_key}"], check=True)
            raise
    print(f"PASS: {args.project} connected to {args.source_repo}; deploy key {created_key}, encrypted Actions Secret configured")


if __name__ == "__main__":
    main()
