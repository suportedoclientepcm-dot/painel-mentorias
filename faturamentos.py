#!/usr/bin/env python3
"""Lê no Jotform os faturamentos informados pelos mentorados (somente leitura).

Segredos do GitHub, lidos das variáveis de ambiente (nunca escreva os valores aqui):
- LISTA_MENTORADOS: JSON com uma linha por mentorado:
  [código do link, nome, "P" (primeira compra) ou "R" (renovação), meses pedidos,
   grupo, início da mentoria anterior, início da vigência, fim da vigência]
  Meses pedidos: a = jan/25, b = fev/25 ... l = dez/25, m = jan/26 ... x = dez/26.
- JOTFORM_CHAVE_1 e JOTFORM_CHAVE_2: chaves de leitura das duas contas.

Não imprime nomes nem valores: o log de um repositório público é público.
Se algo falhar aqui, o resto do painel continua funcionando.
"""
import datetime
import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

FORMULARIOS = [("JOTFORM_CHAVE_1", "263615381127052"), ("JOTFORM_CHAVE_2", "263635770181056")]
MESES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
NOMES = ["janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho",
         "agosto", "setembro", "outubro", "novembro", "dezembro"]
POR_PAGINA = 1000


def simples(s):
    s = unicodedata.normalize("NFD", str(s or "")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", s).strip().lower()


def mes_da_letra(letra):
    n = ord(letra) - 97
    return f"{MESES[n % 12]}/{25 + n // 12}"


def mes_do_titulo(titulo):
    m = re.fullmatch(r"([a-z]+) de 20(\d\d)", simples(titulo))
    return f"{MESES[NOMES.index(m[1])]}/{m[2]}" if m and m[1] in NOMES else None


def valor(texto):
    """'273.500,28', 'R$ 10000', '17.765', '200 mil' ou '200k' viram número. None se não der para entender."""
    t = simples(texto).replace("r$", "").replace(" ", "")
    m = re.fullmatch(r"([\d.,]+)(mil|k|milhoes|milhao|mi)?(reais)?", t)
    if not m:
        return None
    n = m[1]
    if "," in n and "." in n:
        n = n.replace(".", "").replace(",", ".") if n.rfind(",") > n.rfind(".") else n.replace(",", "")
    elif "," in n:
        n = n.replace(",", "") if re.fullmatch(r"\d{1,3}(,\d{3})+", n) and n.count(",") > 1 else n.replace(",", ".")
    elif re.fullmatch(r"[1-9]\d{0,2}(\.\d{3})+", n):
        n = n.replace(".", "") if not (m[2] and n.count(".") == 1) else n
    if not m[2] and not re.fullmatch(r"\d+(\.\d{1,2})?", n):
        return None  # ex.: '35.0000' (35 mil ou 350 mil?): melhor avisar do que adivinhar
    try:
        v = float(n)
    except ValueError:
        return None
    return round(v * {"mil": 1e3, "k": 1e3, "mi": 1e6, "milhao": 1e6, "milhoes": 1e6}.get(m[2], 1), 2)


def pedido(caminho, chave, no_endereco=False):
    """A chave vai no cabeçalho; no_endereco usa a outra forma prevista pelo Jotform."""
    url = f"https://api.jotform.com/{caminho}"
    cab = {"User-Agent": "dashboard-mentorias"}
    if no_endereco:
        url += ("&" if "?" in url else "?") + "apiKey=" + urllib.parse.quote(chave)
    else:
        cab["APIKEY"] = chave
    with urllib.request.urlopen(urllib.request.Request(url, headers=cab), timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def diagnostico(chave):
    """Diz por que a chave foi recusada, sem mostrar a chave."""
    formato = "formato esperado" if re.fullmatch(r"[0-9a-f]{32}", chave) else f"formato diferente ({len(chave)} caracteres)"
    try:
        pedido("user", chave, True)
        return formato + ", chave válida mas sem acesso a este formulário"
    except urllib.error.HTTPError as e:
        return f"{formato}, chave recusada ({e.code})"
    except Exception as e:
        return f"{formato}, {type(e).__name__}"


def respostas(chave, formulario, no_endereco=False):
    saida, inicio = [], 0
    while True:
        for tentativa in range(4):
            try:
                lote = pedido(f"form/{formulario}/submissions?limit={POR_PAGINA}&offset={inicio}", chave, no_endereco)["content"]
                break
            except urllib.error.HTTPError as e:
                if e.code == 401 and not no_endereco:
                    return respostas(chave, formulario, True)
                if e.code in (400, 401, 403, 404) or tentativa == 3:
                    raise
                time.sleep(3 * (tentativa + 1))
            except Exception:
                if tentativa == 3:
                    raise
                time.sleep(3 * (tentativa + 1))
        saida += lote
        if len(lote) < POR_PAGINA:
            return [x for x in saida if x.get("status", "ACTIVE") == "ACTIVE"]
        inicio += POR_PAGINA


def ler(resposta):
    """Devolve (código, letras dos meses, {mês: valor}, meses que não deu para entender)."""
    codigo, letras, vals, ruins = "", "", {}, []
    for a in (resposta.get("answers") or {}).values():
        r = a.get("answer")
        if not isinstance(r, str) or not r.strip():
            continue
        titulo = simples(a.get("text"))
        if titulo == "codigo":
            codigo = r.strip().lower()
        elif titulo == "meses":
            letras = re.sub(r"[^a-z]", "", r.lower())
        else:
            mes = mes_do_titulo(a.get("text"))
            if mes:
                v = valor(r)
                if v is None:
                    ruins.append(mes)
                else:
                    vals[mes] = v
    return codigo, letras, vals, ruins


def atualizar(linha, contratos):
    """Usa o Gestão Click para acompanhar renovação, cancelamento e correção de vigência."""
    L = sorted([c for c in contratos if c["i"]], key=lambda c: c["i"])
    if not L:
        return True
    if L[-1]["s"] == "CANCELADA" and L[-1]["i"] >= linha["inicio"]:
        return False
    L = [c for c in L if c["s"] != "CANCELADA" and c["i"] >= linha["inicio"]]
    if L:
        u = L[-1]
        dias = (datetime.date.fromisoformat(u["i"]) - datetime.date.fromisoformat(linha["inicio"])).days
        if dias > 60:
            linha["inicioAnterior"], linha["tipo"] = linha["inicio"], "Renovação"
        linha["inicio"], linha["fim"] = u["i"], u["f"] or linha["fim"]
        linha["mentoria"] = u["g"].upper()
    return True


def montar(contratos):
    bruto = os.environ.get("LISTA_MENTORADOS", "").strip()
    if not bruto:
        return {"linhas": [], "avisos": ["Falta o segredo LISTA_MENTORADOS no GitHub."]}
    try:
        lista = json.loads(bruto)
    except ValueError:
        return {"linhas": [], "avisos": ["O segredo LISTA_MENTORADOS está incompleto. Cole o arquivo inteiro de novo."]}
    avisos, porCodigo = [], {}
    chaves = {n: os.environ.get(n, "").strip() for n, _ in FORMULARIOS}
    for nome, formulario in FORMULARIOS:
        # tenta primeiro a chave da própria conta e depois a outra, caso tenham sido trocadas
        R, falhas = None, []
        for n in [nome] + [x for x in chaves if x != nome]:
            if not chaves[n]:
                falhas.append("vazia")
                continue
            try:
                R = respostas(chaves[n], formulario)
                break
            except urllib.error.HTTPError as e:
                falhas.append(str(e.code))
            except Exception as e:
                falhas.append(type(e).__name__)
        if R is None:
            print(f"Jotform, conta {nome[-1]}: falhas {', '.join(falhas)}"
                  + (f" | {diagnostico(chaves[nome])}" if chaves[nome] else ""))
            if not chaves[nome]:
                avisos.append(f"Falta o segredo {nome} no GitHub: as respostas dessa conta não entraram.")
            elif falhas[0] in ("401", "403"):
                avisos.append(f"O Jotform não aceitou a chave {nome} (erro {falhas[0]}). Crie uma chave nova na conta {nome[-1]} e troque o segredo.")
            else:
                avisos.append(f"Não consegui ler as respostas da conta {nome[-1]} do Jotform nesta atualização (erro {falhas[0]}).")
            continue
        # da mais antiga para a mais nova: se a pessoa responder de novo, vale a última
        for x in sorted(R, key=lambda x: str(x.get("created_at"))):
            codigo, letras, vals, ruins = ler(x)
            if codigo:
                p = porCodigo.setdefault(codigo, {"letras": set(), "vals": {}, "ruins": set()})
                p["letras"] |= set(letras)
                p["vals"].update(vals)
                p["ruins"] = (p["ruins"] | set(ruins)) - set(vals)

    porNome = {}
    for c in contratos:
        porNome.setdefault(simples(c["nome"]), []).append(c)
    linhas, sem = [], []
    for codigo, nome, tipo, letras, grupo, ia, i, f in lista:
        p = porCodigo.pop(codigo.lower(), {"letras": set(), "vals": {}, "ruins": set()})
        o = {"cliente": nome, "mentoria": grupo, "tipo": "Renovação" if tipo == "R" else "Primeira compra",
             "inicio": i, "fim": f, "inicioAnterior": ia}
        achou = porNome.get(simples(nome), [])
        if not achou:  # nome completado no Gestão Click: mesmas palavras e mesma vigência
            partes = set(simples(nome).split())
            iguais = [L for n, L in porNome.items() if partes <= set(n.split()) and any(c["i"] == i for c in L)]
            if len(iguais) == 1:
                achou = iguais[0]
                o["cliente"] = achou[-1]["nome"]
        if not achou:
            sem.append(nome)
        if not atualizar(o, achou):
            continue
        meses = {mes_da_letra(x): None for x in sorted(set(letras) | p["letras"])}
        meses.update(p["vals"])
        o["meses"] = meses
        linhas.append(o)
        if p["ruins"]:
            avisos.append(f"{nome}: não entendi o valor de {', '.join(sorted(p['ruins']))}. Confira no Jotform.")
    if sem:
        avisos.append("Não encontrados no Gestão Click com este nome (uso a vigência da lista): " + ", ".join(sem) + ".")
    extra = sum(1 for p in porCodigo.values() if p["vals"])
    if extra:
        avisos.append(f"{extra} resposta(s) com código fora da lista de mentorados.")
    print(f"Faturamentos: {len(linhas)} mentorados na lista.")
    return {"linhas": linhas, "avisos": avisos}
