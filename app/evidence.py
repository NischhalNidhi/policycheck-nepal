"""Evidence seal: a SHA-256 fingerprint for every screenshot and every table of a scan,
and one Ed25519 signature over the list of fingerprints."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from app import config


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")


def _key_path() -> Path:
    return config.KEY_DIR / "signing_key.pem"


def load_or_create_key() -> Ed25519PrivateKey:
    path = _key_path()
    if path.exists():
        return serialization.load_pem_private_key(path.read_bytes(), password=None)
    key = Ed25519PrivateKey.generate()
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    (config.KEY_DIR / "signing_key.pub.pem").write_bytes(public_pem(key))
    return key


def public_pem(key: Ed25519PrivateKey) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


def build_entries(scan_dir: Path, tables: dict[str, list[dict]], signed_at: float) -> dict[str, str]:
    entries = {f"file:{p.name}": sha256(p.read_bytes()) for p in sorted(scan_dir.glob("*.png"))}
    entries["meta:signed_at"] = sha256(repr(float(signed_at)).encode())
    obs = scan_dir / "observations.json"
    if obs.exists():
        entries["file:observations.json"] = sha256(obs.read_bytes())
    for name, rows in sorted(tables.items()):
        entries[f"table:{name}"] = sha256(canonical(rows))
    return entries


def root_of(entries: dict[str, str]) -> str:
    return sha256(canonical(entries))


def sign(entries: dict[str, str], signed_at: float) -> dict:
    key = load_or_create_key()
    root = root_of(entries)
    return {"root_hash": root, "signature": key.sign(root.encode()).hex(), "signed_at": signed_at,
            "entries": json.dumps(entries, sort_keys=True)}


def verify(signed_entries: dict[str, str], root_hash: str, signature: str, current: dict[str, str]) -> dict:
    """Compare what was signed with what is on disk and in the database now."""
    rows = []
    for name in sorted(set(signed_entries) | set(current)):
        expected, actual = signed_entries.get(name), current.get(name)
        rows.append({"name": name, "ok": expected == actual, "expected": expected or "(missing)", "actual": actual or "(missing)"})
    try:
        pub = serialization.load_pem_public_key((config.KEY_DIR / "signing_key.pub.pem").read_bytes())
        pub.verify(bytes.fromhex(signature), root_hash.encode())
        signature_ok = root_of(signed_entries) == root_hash
    except (InvalidSignature, ValueError, OSError, TypeError):
        signature_ok = False
    return {"ok": signature_ok and all(r["ok"] for r in rows), "signature_ok": signature_ok, "rows": rows}
