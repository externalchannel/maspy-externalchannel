# -*- coding: utf-8 -*-
"""Checks that the installed MASPY was not modified.

Compares the SHA-256 of every file of the maspy-ml distribution with the digest recorded in the
installation manifest (RECORD).

Usage: python check_maspy_integrity.py
"""
import base64
import hashlib
import importlib.metadata as md
import sys

DISTRIBUTION = "maspy-ml"

d = md.distribution(DISTRIBUTION)
matching, diverging, no_digest = [], [], []
for file in d.files or []:
    if not file.hash:
        no_digest.append(str(file))
        continue
    data = open(file.locate(), "rb").read()
    digest = base64.urlsafe_b64encode(
        hashlib.new(file.hash.mode, data).digest()).rstrip(b"=").decode()
    (matching if digest == file.hash.value else diverging).append(str(file))

print(f"distribution           : {d.metadata['Name']} {d.version}")
print(f"with digest in RECORD  : {len(matching) + len(diverging)}")
print(f"matching               : {len(matching)}")
print(f"diverging              : {diverging or 'none'}")
print(f"without digest         : {len(no_digest)}")
print()
ok = not diverging and matching
print("VERDICT:", "INTACT" if ok else "MODIFIED")
sys.exit(0 if ok else 1)
