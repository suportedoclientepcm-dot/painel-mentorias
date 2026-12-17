#!/usr/bin/env python3
"""Criptografa dados.json (AES-256-GCM, chave derivada da senha com PBKDF2) e grava site/dados.enc.json.

A senha vem da variável de ambiente DASHBOARD_SENHA (segredo do GitHub).
O dashboard (index.html) descriptografa no navegador quando a pessoa digita a mesma senha.
"""
import base64
import hashlib
import json
import os
import sys

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ITERACOES = 600_000
senha = os.environ.get("DASHBOARD_SENHA", "")
if len(senha) < 12:
    sys.exit("Defina o segredo DASHBOARD_SENHA com pelo menos 12 caracteres.")

dados = open("dados.json", "rb").read()
sal, iv = os.urandom(16), os.urandom(12)
chave = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), sal, ITERACOES, 32)
cifrado = AESGCM(chave).encrypt(iv, dados, None)

b64 = lambda x: base64.b64encode(x).decode("ascii")
os.makedirs("site", exist_ok=True)
with open("site/dados.enc.json", "w", encoding="utf-8") as f:
    json.dump({"v": 1, "iter": ITERACOES, "salt": b64(sal), "iv": b64(iv), "ct": b64(cifrado)}, f, separators=(",", ":"))
print("dados.enc.json gerado.")
