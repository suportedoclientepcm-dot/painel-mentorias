#!/usr/bin/env python3
"""Gera o arquivo dados.json do Dashboard de Mentorias a partir da API do Gestão Click.

- Somente leitura (apenas requisições GET).
- Lê os tokens das variáveis de ambiente GESTAOCLICK_ACCESS_TOKEN e
  GESTAOCLICK_SECRET_ACCESS_TOKEN (nunca coloque tokens no código).
- Não imprime dados pessoais no log, apenas contagens e totais.
- Não grava CPF, e-mail nem telefone no dados.json.
"""
import datetime
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request

import faturamentos

BASE = "https://api.gestaoclick.com"
HEADERS = {
    "Content-Type": "application/json",
    "access-token": os.environ.get("GESTAOCLICK_ACCESS_TOKEN", ""),
    "secret-access-token": os.environ.get("GESTAOCLICK_SECRET_ACCESS_TOKEN", ""),
    "User-Agent": "dashboard-mentorias",
}
GRUPOS = ["Black", "Gold", "Master Mind", "Start"]
PERIODO = {"data_inicio": "2024-01-01", "data_fim": "2030-12-31"}
FUSO_BR = datetime.timezone(datetime.timedelta(hours=-3))


# ---------------------------------------------------------------- API
def get(ep, params, tentativas=4):
    qs = "&".join(f"{k}={v}" for k, v in params.items())
    for t in range(tentativas):
        time.sleep(0.4)  # limite da API: 3 requisições por segundo
        req = urllib.request.Request(f"{BASE}/{ep}?{qs}", headers=HEADERS)
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and t < tentativas - 1:
                time.sleep(3 * (t + 1))
                continue
            sys.exit(f"Erro HTTP {e.code} ao consultar /{ep}")
        except Exception as e:
            if t < tentativas - 1:
                time.sleep(3 * (t + 1))
                continue
            sys.exit(f"Falha de rede ao consultar /{ep}: {type(e).__name__}")


def tudo(ep, extra=None):
    """Percorre todas as páginas e confere se veio o total anunciado pela API."""
    saida, pagina, total = [], 1, None
    while True:
        p = {"limite": 100, "pagina": pagina}
        p.update(extra or {})
        b = get(ep, p)
        if total is None:
            total = int(b["meta"]["total_registros"])
        saida += b["data"]
        if not b["meta"].get("proxima_pagina"):
            break
        pagina += 1
    if len(saida) != total:
        sys.exit(f"/{ep}: vieram {len(saida)} registros, mas a API anunciou {total}")
    return saida


# ---------------------------------------------------------------- utilidades
def dmy(s):
    s = str(s or "")
    m = re.match(r"\s*(\d{2})/(\d{2})/(\d{4})", s)
    if m:
        return f"{m[3]}-{m[2]}-{m[1]}"
    m = re.match(r"\s*(\d{4}-\d{2}-\d{2})", s)
    return m[1] if m else ""


def num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return 0.0


def atributos(venda):
    o = {}
    for a in venda.get("atributos") or []:
        a = a.get("atributo", a)
        o[str(a.get("descricao", "")).strip().upper()] = str(a.get("conteudo", "")).strip()
    return o


def grupo(g):
    for x in GRUPOS:
        if g.lower().startswith(x.lower().split()[0]):
            return x
    return g


def idnum(v):
    v = str(v)
    return int(v) if v.isdigit() else v


def valor_mensal(c):
    try:
        d = math.floor(
            (datetime.date.fromisoformat(c["f"]) - datetime.date.fromisoformat(c["i"])).days / 30.4375 + 0.5
        )
    except ValueError:
        return 0
    return round(c["v"] / d, 2) if c["v"] > 0 and d > 0 else 0


# ---------------------------------------------------------------- principal
def main():
    if not HEADERS["access-token"] or not HEADERS["secret-access-token"]:
        sys.exit("Tokens não encontrados nas variáveis de ambiente.")
    hoje = datetime.datetime.now(FUSO_BR).date().isoformat()

    # 1) Vendas de mentoria (as que têm o campo extra GRUPO MENTORIA)
    vendas = tudo("vendas")
    C = []
    for v in vendas:
        a = atributos(v)
        if not a.get("GRUPO MENTORIA"):
            continue
        C.append({
            "n": str(v["codigo"]),
            "cod": idnum(v["cliente_id"]),
            "nome": str(v["nome_cliente"]).strip(),
            "np": int(v.get("numero_parcelas") or 0),
            "v": num(v.get("valor_total")),
            "d": dmy(v.get("data")),  # data da venda
            "sv": str(v.get("nome_situacao") or "").strip(),  # situação da venda
            "g": grupo(a["GRUPO MENTORIA"]),
            "i": dmy(a.get("VIGÊNCIA INICIAL")),
            "f": dmy(a.get("VIGÊNCIA FINAL")),
            "t": a.get("TIPO DE COMPRA", "").upper(),
            "s": a.get("STATUS ASSINATURA", "").upper(),
            "c": dmy(a.get("DATA CANCELAMENTO")),
        })

    # 2) Estado de cada cliente
    UF = {}
    for cl in tudo("clientes"):
        for e in cl.get("enderecos") or []:
            u = str((e.get("endereco") or e).get("estado", "")).strip().upper()
            if u:
                UF[str(cl["id"])] = u
                break

    # 3) Mentorados (um por cliente, usando a venda mais recente)
    by = {}
    for c in C:
        by.setdefault(c["cod"], []).append(c)
    m = []
    for cod, L in by.items():
        L.sort(key=lambda x: x["i"])
        ult = L[-1]
        sit, sd, mo = "Ativo", "", ""
        if ult["s"] == "CANCELADA":
            sit, sd, mo = "Cancelado", ult["c"] or ult["f"], "Cancelamento"
        elif ult["s"] == "NÃO RENOVADA":
            sit, mo = "Não renovou", "Não renovou"
        m.append([cod, ult["nome"], "", UF.get(str(cod), ""), ult["g"], L[0]["i"], ult["f"],
                  sit, sd, mo, valor_mensal(ult)])

    # 4) Renovações
    r = []
    for c in C:
        if c["s"] == "RENOVADA":
            nx = sorted([x for x in by[c["cod"]] if x["n"] != c["n"] and x["i"] > c["i"]], key=lambda x: x["i"])
            rn = next((x for x in nx if x["t"] == "RENOVAÇÃO"), nx[0] if nx else None)
            r.append([c["cod"], c["nome"], rn["i"] if rn else c["f"], "Sim", ""])
        elif c["s"] == "NÃO RENOVADA":
            r.append([c["cod"], c["nome"], c["f"], "Não", ""])
    r.sort(key=lambda x: x[2])

    # 5) Parcelas (Contas a receber ligadas às vendas de mentoria)
    K = {c["n"]: c for c in C}
    por_venda = {}
    outras = 0
    for x in tudo("recebimentos", PERIODO):
        mt = re.search(r"n[ºo°]\s*(\d+)", x.get("descricao") or "")
        c = K.get(mt[1]) if mt else None
        if c is None:
            outras += 1
            continue
        por_venda.setdefault(c["n"], []).append(x)
    p = []
    for n, L in por_venda.items():
        c = K[n]
        L.sort(key=lambda x: (x["data_vencimento"], str(x["id"])))
        for i, x in enumerate(L, 1):
            venc = dmy(x["data_vencimento"])
            if str(x.get("liquidado")) == "1":
                st, liq = "Quitada", dmy(x.get("data_liquidacao"))
            else:
                st, liq = ("Vencida" if venc < hoje else "Em aberto"), ""
            p.append([c["cod"], c["nome"], f"{i}/{c['np'] or len(L)}", venc,
                      num(x.get("valor_total") or x.get("valor")), st, liq])
    p.sort(key=lambda x: x[3])

    # 6) Vendas (faturamento pela data da venda; o painel separa bruto e líquido)
    vd = []
    for c in C:
        sv = c["sv"]
        if c["s"] == "CANCELADA" and "cancel" not in sv.lower():
            sv = f"{sv} (cancelada)".strip()
        vd.append([c["cod"], c["nome"], c["n"], c["d"], c["v"],
                   "Renovação" if c["t"] == "RENOVAÇÃO" else "Primeira compra", sv, c["g"]])
    vd.sort(key=lambda x: x[3])

    # 7) Conferência de parcelas (vendas canceladas perdem parcelas futuras: é esperado)
    nao_canc = [c for c in C if c["s"] != "CANCELADA"]
    bad = [c["n"] for c in nao_canc if c["np"] and len(por_venda.get(c["n"], [])) != c["np"]]
    canc_dif = sum(1 for c in C if c["s"] == "CANCELADA" and c["np"] and len(por_venda.get(c["n"], [])) != c["np"])
    note = (f"{len(bad)} de {len(nao_canc)} vendas (exceto canceladas) com menos/mais parcelas "
            f"no Contas a receber do que na venda"
            + (f" (nºs {', '.join(bad)})" if len(bad) <= 25 else "")) if bad else ""

    # 8) Faturamento informado pelos mentorados (aba "Evolução dos mentorados")
    try:
        fat = faturamentos.montar(C)
    except Exception as e:
        print(f"Faturamentos: falha {type(e).__name__}")
        fat = {"linhas": [], "avisos": ["Não consegui montar os faturamentos nesta atualização."]}

    dados = {"m": m, "r": r, "p": p, "v": vd, "fat": fat, "ver": 3, "note": note,
             "geradoEm": datetime.datetime.now(FUSO_BR).isoformat(timespec="seconds")}
    with open("dados.json", "w", encoding="utf-8") as fh:
        json.dump(dados, fh, ensure_ascii=False, separators=(",", ":"))

    # ----- resumo (sem dados pessoais). Em repositório público o log é público:
    # com SILENCIOSO=1 nada além da confirmação é impresso.
    if os.environ.get("SILENCIOSO") == "1":
        print("dados.json gerado com sucesso.")
        return
    tot =lambda st: sum(x[4] for x in p if x[5] == st)
    print(f"Vendas lidas: {len(vendas)} | vendas de mentoria: {len(C)} | mentorados: {len(m)}")
    print(f"Renovações registradas: {len(r)} | parcelas de mentoria: {len(p)} | recebimentos de outras vendas: {outras}")
    print(f"Parcelas: quitadas R$ {tot('Quitada'):,.2f} | em aberto R$ {tot('Em aberto'):,.2f} | vencidas R$ {tot('Vencida'):,.2f}")
    print(f"Vendas canceladas com parcelas removidas (esperado): {canc_dif}")
    print(f"Vendas NÃO canceladas com divergência de parcelas: {len(bad)}")
    if bad:
        print("  nºs das vendas:", ", ".join(bad))
    sem_uf = sum(1 for x in m if not x[3])
    print(f"Mentorados sem estado cadastrado: {sem_uf}")
    print("dados.json gerado com sucesso.")


if __name__ == "__main__":
    main()