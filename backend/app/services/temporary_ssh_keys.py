"""Normalize AWS temporary private keys in memory before attaching their certificate."""
import asyncssh
from cryptography.hazmat.primitives.serialization import (
    load_pem_private_key, load_ssh_private_key, Encoding, PrivateFormat, NoEncryption,
)
from app.services.remote_exec import RemoteExecError


def keypair(access: dict):
    try:
        raw = access["privateKey"].encode("utf-8")
        private = load_ssh_private_key(raw, None) if raw.startswith(b"-----BEGIN OPENSSH") else load_pem_private_key(raw, None)
        # AsyncSSH 2.17 can leave the ECDSA public point empty for PEM keys without
        # an explicit public component. OpenSSH serialization derives that point.
        normalized = private.private_bytes(Encoding.PEM, PrivateFormat.OpenSSH, NoEncryption())
        key = asyncssh.import_private_key(normalized)
        cert = asyncssh.import_certificate(access["certKey"])
        if key.public_data != cert.key.public_data:
            raise ValueError("Certificate key mismatch")
        return key, cert
    except (KeyError, ValueError, TypeError, asyncssh.KeyImportError) as exc:
        raise RemoteExecError("AWS 临时 SSH 密钥或证书无法配对，请重新获取后重试") from exc
