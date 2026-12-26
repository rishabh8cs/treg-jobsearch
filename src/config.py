"""Paths and secrets. Secrets are read at run time and never logged."""
import os
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

class MissingSecret(Exception):
    pass

def keychain(service):
    result = subprocess.run(["security", "find-generic-password", "-s", service, "-w"],
                            capture_output=True, text=True)
    value = result.stdout.strip()
    if result.returncode or not value:
        raise MissingSecret(f"Keychain item {service} not found")
    return value

def treg_token(read=keychain):
    return read("treg-agent-token")

def cloudflare_token(read=keychain):
    return os.environ.get("CLOUDFLARE_AUTH_TOKEN") or read("cloudflare-ai-token")

def load(root=ROOT):
    path = Path(root) / "config.yaml"
    return (yaml.safe_load(path.read_text()) or {}) if path.exists() else {}

def account_id(root=ROOT):
    value = os.environ.get("CLOUDFLARE_ACCOUNT_ID") or load(root).get("cloudflare_account_id")
    if not value:
        raise MissingSecret("Cloudflare account ID not set")
    return value

def email_token(read=keychain):
    return read("cloudflare-email-token")
