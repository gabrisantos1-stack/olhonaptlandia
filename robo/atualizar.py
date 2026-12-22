#!/usr/bin/env python3
"""Robô do Radar para câmaras que usam o SAPL 3.1 (sistema gratuito do Interlegis/Senado).

Tudo que muda de uma cidade para outra está em cidade.json. Aqui não precisa mexer.
Se a coleta vier incompleta ou estranha, o robô para com erro e o site continua
com a última versão boa.

  python robo/atualizar.py              # coleta tudo e monta o site
  python robo/atualizar.py --testar     # só diz se a câmara serve, sem gravar nada
"""
import collections, datetime, io, json, os, re, sys, time, unicodedata, urllib.error, urllib.parse, urllib.request
from zoneinfo import ZoneInfo

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.path.join(RAIZ, "site")
CFG = json.load(open(os.path.join(RAIZ, "cidade.json"), encoding="utf-8"))
BASE = CFG["endereco_do_sistema"].rstrip("/")
if not CFG.get("endereco_do_site"):  # sem domínio próprio: usa o endereço gratuito do GitHub
    _dono, _, _repo = os.environ.get("GITHUB_REPOSITORY", "/").partition("/")
    CFG["endereco_do_site"] = f"https://{_dono}.github.io/{_repo}/" if _repo else BASE
UA = f"Mozilla/5.0 (compatible; RadarCidadao/1.0; projeto civico; +{CFG['endereco_do_site']})"
AGORA = datetime.datetime.now(ZoneInfo("America/Sao_Paulo"))
HOJE = AGORA.date().isoformat()


def pausa_pedida():
    """Muitas câmaras dizem em /robots.txt quantos segundos esperar entre uma leitura e outra. O robô obedece."""
    try:
        r = urllib.request.Request(BASE + "/robots.txt", headers={"User-Agent": UA})
        txt = urllib.request.urlopen(r, timeout=60).read().decode("utf-8", "ignore")
        geral = re.split(r"(?im)^user-agent:\s*\*\s*$", txt)[1:]
        m = re.search(r"(?im)^crawl-delay:\s*(\d+)", re.split(r"(?im)^user-agent:", geral[-1])[0]) if geral else None
        return min(int(m.group(1)), 60) if m else 1
    except Exception:
        return 1


PAUSA, ULTIMA, LEITURAS, INICIO = None, 0.0, 0, time.time()


def abrir(url, tries=4):
    global PAUSA, ULTIMA, LEITURAS
    LEITURAS += 1
    if PAUSA is None:
        PAUSA = pausa_pedida()
        print(f"  intervalo entre leituras: {PAUSA}s", flush=True)
    err = None
    for t in range(tries):
        time.sleep(max(0, ULTIMA + PAUSA - time.time()))
        ULTIMA = time.time()
        try:
            r = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(r, timeout=60) as f:
                return f.read()
        except urllib.error.HTTPError as e:
            if e.code in (400, 401, 403, 404):
                raise RuntimeError(f"a Câmara recusou {url}: erro {e.code}")
            err = e
        except Exception as e:  # rede instável ou servidor ocupado: espera e tenta de novo
            err = e
        time.sleep(3 + 4 * t)
    raise RuntimeError(f"falha ao buscar {url}: {err!r}")


def tudo(caminho, **filtros):
    """Baixa todas as páginas de uma lista e confere se veio a quantidade que o sistema anunciou."""
    out, pg = [], 1
    while True:
        q = urllib.parse.urlencode({**filtros, "o": "id", "page_size": 100, "page": pg})
        d = json.loads(abrir(f"{BASE}/api/{caminho}/?{q}"))
        out += d["results"]
        if not d["pagination"]["next_page"]:
            break
        pg += 1
    unicos = list({x["id"]: x for x in out}.values())
    if len(unicos) < d["pagination"]["total_entries"]:
        raise RuntimeError(f"{caminho}: vieram {len(unicos)} de {d['pagination']['total_entries']}")
    print(f"  {caminho}: {len(unicos)}", flush=True)
    return unicos


def recentes(caminho, serve):
    """Lê do mais novo para o mais antigo e para quando só vier dado de mandatos passados."""
    out, pg, vazias = {}, 1, 0
    while True:
        d = json.loads(abrir(f"{BASE}/api/{caminho}/?o=-id&page_size=100&page={pg}"))
        bons = [x for x in d["results"] if serve(x)]
        out.update({x["id"]: x for x in bons})
        vazias = 0 if bons else vazias + 1
        if not d["pagination"]["next_page"] or vazias == 2:
            break
        pg += 1
    print(f"  {caminho}: {len(out)} deste mandato ({pg} de {d['pagination']['total_pages']} páginas)", flush=True)
    return list(out.values())


def coletar():
    legs = tudo("parlamentares/legislatura")
    atual = [l for l in legs if l["data_inicio"] <= HOJE <= l["data_fim"]]
    if not atual:
        sys.exit("A Câmara não cadastrou a legislatura atual: esta cidade não serve.")
    leg = atual[-1]
    ini = leg["data_inicio"]
    anos = range(int(ini[:4]), int(HOJE[:4]) + 1)
    c = dict(leg=leg, mand=tudo("parlamentares/mandato", legislatura=leg["id"]),
             parl=tudo("parlamentares/parlamentar"), fil=tudo("parlamentares/filiacao"),
             part=tudo("parlamentares/partido"), sess=tudo("sessao/sessaoplenaria", legislatura=leg["id"]),
             just=tudo("sessao/justificativaausencia"),
             tipos=tudo("materia/tipomaterialegislativa"), autores=tudo("base/autor"),
             tipoautor=tudo("base/tipoautor"), regs=tudo("sessao/registrovotacao", data_hora__gte=ini),
             votos=tudo("sessao/votoparlamentar", data_hora__gte=ini), mesa=tudo("parlamentares/composicaomesa"),
             mesas=tudo("parlamentares/mesadiretora"), cargos=tudo("parlamentares/cargomesa"),
             mats=[m for a in anos for m in tudo("materia/materialegislativa", ano=a)])
    ids = {s["id"] for s in c["sess"]}
    c["pres"] = recentes("sessao/sessaoplenariapresenca", lambda x: x["sessao_plenaria"] in ids)
    c["sess"] = [s for s in c["sess"] if s["legislatura"] == leg["id"]]
    c["mand"] = [m for m in c["mand"] if m["legislatura"] == leg["id"]]
    c["mats"] = [m for m in c["mats"] if ini <= m["data_apresentacao"] <= HOJE]
    return c


# ------------------------------------------------------------------ classificação
def nm(s):
    return "".join(c for c in unicodedata.normalize("NFD", (s or "").lower()) if unicodedata.category(c) != "Mn")


HOM_M = re.compile(r"mocao de (pesar|parabeniza|congratula|aplauso|louvor|reconhecimento|agradecimento|homenagem|merito|honra|gratidao|felicita|elogio)")
HOM_T = re.compile(r"titulo (de )?cidad|titulo honor|medalha|diploma|honorific|denominac|denomina |denomina-se|da nome|institui o dia |institui a semana|institui o mes |dia municipal d|semana municipal d|calendario oficial|data comemorativa")
PERGUNTA = re.compile(r"informac|esclarec|convoc|convid|prestac|copia d|explicac|audiencia publica|relatorio")


def grupo(tipo, ementa):
    """b = pedido de melhoria, c = cobrança, h = homenagem, l = proposta de lei, o = outros."""
    e, tp = " ".join(nm(ementa).split()), nm(tipo)
    if tp.startswith("mocao"):
        return "c" if "apelo" in e else "h" if HOM_M.search(e) or HOM_T.search(e) or "mocao de" not in e else "o"
    if tp.startswith("requerimento"):  # em muitas câmaras o requerimento também serve para pedir obra
        return "c" if PERGUNTA.search(e) else "b"
    if HOM_T.search(e):
        return "h"
    if tp.startswith("indicacao"):
        return "b"
    return "l" if re.match(r"projeto de lei|projeto indicativo|anteprojeto|proposta de emenda|emenda|substitutivo", tp) else "o"


PRE = r"(?:Povoado|Localidade|Comunidade|Assentamento|Distrito|Sítio|Bairro|Jardim|Jd\.?|Parque|Pq\.?|Vila|Residencial|Res\.|Chácaras?|Chacaras?|Loteamento|Núcleo|Conjunto Habitacional|Condomínio|Recanto|Remanso|Nova|Novo)"
W = r"(?:[A-ZÁÉÍÓÚÂÊÔÃÕÇ][\wáéíóúâêôãõçÁÉÍÓÚÂÊÔÃÕÇ'’]*|I{1,3}|IV|V|\d{1,2})"
RX_BAIRRO = re.compile(rf"\b((?i:{PRE}))\s+({W}(?:\s+(?:(?i:de|da|do|dos|das|e)\s+)?{W}){{0,3}})")
ALIAS = {"jd": "Jardim", "jd.": "Jardim", "pq": "Parque", "pq.": "Parque", "res.": "Residencial",
         "povoado": "Povoado", "localidade": "Localidade", "comunidade": "Comunidade", "assentamento": "Assentamento",
         "distrito": "Distrito", "bairro": "Bairro", "vila": "Vila", "chacaras": "Chácaras", "chacara": "Chácara"}


# Assunto de cada proposta, pelas palavras do texto oficial (a primeira regra que casar vale).
ASSUNTOS = [
    ("luz", r"iluminac|lampada|luminaria|poste|\bled\b"),
    ("tra", r"quebra[- ]?mola|redutor de velocidade"),
    ("asf", r"estrada|calcamento|passagem molhada|tapa[- ]buraco|buraco|asfalt|recape|pavimenta"),
    ("tra", r"sinalizac|lombada|transito|semaforo|faixa de pedestre|redutor|rotatoria|estacionamento|placa"),
    ("agu", r"esgoto|vazamento|drenagem|alagamento|enchente|agua|bueiro|boca de lobo|galeria pluvial"),
    ("lim", r"rocag|limpeza|capina|poda|mato|entulho|cata[- ]bagulho|arvore|descarte"),
    ("cal", r"calcada|passeio publico|sarjet|meio[- ]fio|guia"),
    ("laz", r"praca|playground|academia ao ar livre|parque|quadra|campo de futebol|area de lazer"),
    ("sau", r"\bubs\b|saude|medic|hospital|\bupa\b|dengue|vacina"),
    ("edu", r"escola|emei|emef|emeb|creche|aluno|educac"),
    ("seg", r"seguranca|guarda municipal|ronda|camera|policia|monitoramento"),
    ("bus", r"onibus|transporte publico|transporte coletivo"),
]
ASSUNTOS = [(k, re.compile(rx)) for k, rx in ASSUNTOS]
HOMENAGENS = [("pes", r"pesar"), ("tit", r"titulo|medalha|diploma|honor"), ("nom", r"denomina|da nome"),
              ("dat", r"institui o dia|institui a semana|dia municipal|semana municipal|calendario|data comemorativa|institui o mes"),
              ("par", r".")]
HOMENAGENS = [(k, re.compile(rx)) for k, rx in HOMENAGENS]


def assunto(c, texto):
    e = nm(texto)
    regras = ASSUNTOS if c in "bc" else HOMENAGENS if c == "h" else []
    return next((k for k, rx in regras if rx.search(e)), "")


RX_RUA = re.compile(rf"\b(Rua|R\.|Avenida|Av\.?|Estrada|Travessa|Alameda|Viela)\s+({W}(?:\s+(?:(?:de|da|do|dos|das|e)\s+)?{W}){{0,5}})")
TIPO_VIA = {"r.": "Rua", "av": "Avenida", "av.": "Avenida"}
CORTE_RUA = re.compile(r"\s+(?:Jardim|Jd\.?|Parque|Pq\.?|Vila|Residencial|Loteamento|Bairro|Remanso|Nova|Novo|Chácaras?|Condomínio|Recanto|Núcleo)\b.*$")


def rua(texto):
    """Primeira rua citada no texto, com nome padronizado, ou None."""
    m = RX_RUA.search(texto)
    if not m:
        return None
    nome = CORTE_RUA.sub("", m.group(2)).strip()
    if len(nome) < 3 or nome.isdigit():
        return None
    return TIPO_VIA.get(m.group(1).lower(), m.group(1)) + " " + nome


# ------------------------------------------------------------------ montagem
def titulo(s):
    """NOME EM CAIXA ALTA vira Nome em Caixa Alta."""
    s = " ".join((s or "").split())
    if not s.isupper():
        return s
    return " ".join(p if len(p) == 2 and p[1] == "." else p.lower() if p.lower() in ("de", "da", "do", "dos", "das", "e")
                    else p.capitalize() for p in s.split())


def lugar(mt):
    """Nome do bairro ou povoado, sem o que vem grudado depois dele."""
    return (ALIAS.get(mt.group(1).lower(), mt.group(1).capitalize()) + " " + re.sub(r"(?i)\s+zona (rural|urbana).*$", "", titulo(mt.group(2)))).strip()


def foto(p):
    """Baixa a foto oficial uma vez e guarda pequena. Sem foto, o site mostra as iniciais."""
    dest = os.path.join(SITE, "fotos", f"{p['id']}.jpg")
    if os.path.exists(dest):
        return 1
    if not p.get("fotografia"):
        return 0
    try:
        from PIL import Image, ImageOps
        im = Image.open(io.BytesIO(abrir(p["fotografia"].replace("http://", "https://"), 2)))
        corte = [int(x) for x in (p.get("cropping") or "").split(",") if x.strip().isdigit()]
        if len(corte) == 4 and corte[2] > corte[0] and corte[3] > corte[1]:
            im = im.crop(corte)
        else:
            im = ImageOps.exif_transpose(im)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        ImageOps.fit(im.convert("RGB"), (320, 320), centering=(.5, .25)).save(dest, quality=86)
        return 1
    except Exception as e:
        print(f"  sem foto de {p['nome_parlamentar']}: {e}", flush=True)
        return 0


def montar(c):
    ini = c["leg"]["data_inicio"]
    parl = {p["id"]: p for p in c["parl"]}
    sigla = {p["id"]: p["sigla"] for p in c["part"]}
    tipos = {t["id"]: t for t in c["tipos"]}

    # mandato: quem está ou esteve no cargo nesta legislatura (o mesmo nome pode ter mais de um período)
    per = collections.defaultdict(list)
    for m in c["mand"]:
        per[m["parlamentar"]].append((m["data_inicio_mandato"] or ini, m["data_fim_mandato"] or "9999", m))
    no_cargo = lambda pid, d: any(a <= d <= b for a, b, _ in per[pid])

    # sessão em que ninguém tem presença registrada: o dado não existe, não é falta
    pres = collections.defaultdict(set)
    for x in c["pres"]:
        pres[x["sessao_plenaria"]].add(x["parlamentar"])
    just = {(x["sessao_plenaria"], x["parlamentar"]) for x in c["just"]}
    passadas = [s for s in c["sess"] if s["data_inicio"] <= HOJE]
    valid = sorted((s for s in passadas if pres[s["id"]]), key=lambda s: (s["data_inicio"], s["id"]))
    semreg = [s for s in passadas if not pres[s["id"]]]
    presentes = {p for s in valid for p in pres[s["id"]]}

    reg = {r["id"]: r for r in c["regs"]}
    mat = {m["id"]: m for m in c["mats"]}
    vot = collections.defaultdict(dict)
    for v in c["votos"]:
        if v["votacao"] in reg and reg[v["votacao"]]["materia"] in mat and v["voto"] in ("Sim", "Não", "Abstenção"):
            vot[v["votacao"]][v["parlamentar"]] = v["voto"]
    unan = sum(1 for x in vot.values() if len(set(x.values())) == 1)
    cod = lambda m: f"{tipos[m['tipo']]['sigla']} {m['numero']}/{m['ano']}"

    mesa_atual = [m["id"] for m in c["mesas"] if (m.get("data_inicio") or "9") <= HOJE <= (m.get("data_fim") or "0")]
    cargo = {x["id"]: x["descricao"] for x in c["cargos"]}
    mesa = {x["parlamentar"]: cargo.get(x["cargo"], "") for x in c["mesa"] if x["mesa_diretora"] in mesa_atual}

    V = []
    for pid, ps in per.items():
        p = parl[pid]
        # cadastro duplicado: inativo e sem uma única presença não vira crachá
        if pid not in presentes and not p["ativo"]:
            print(f"  ignorado (cadastro inativo, sem presença): {p['nome_parlamentar']}", flush=True)
            continue
        fs = sorted((f for f in c["fil"] if f["parlamentar"] == pid),
                    key=lambda f: (f["data_desfiliacao"] is None, f["data"] or ""))
        fr = collections.Counter("P" if pid in pres[s["id"]] else "A" if (s["id"], pid) in just else "F"
                                 for s in valid if no_cargo(pid, s["data_inicio"]))
        meus = [(k, v[pid]) for k, v in vot.items() if pid in v]
        vc = collections.Counter(x for _, x in meus)
        naos = []
        for k, x in meus:
            if x != "Sim":
                m = mat[reg[k]["materia"]]
                naos.append(dict(t=cod(m), d=(reg[k]["data_hora"] or m["data_apresentacao"])[:10], e=m["ementa"][:300],
                                 u=f"{BASE}/materia/{m['id']}", v="nao" if x == "Não" else "abstencao", a=""))
        naos.sort(key=lambda x: x["d"], reverse=True)
        nome = titulo(p["nome_parlamentar"])
        V.append(dict(id=str(pid), nome=titulo(p["nome_completo"]), ap=CFG.get("apelidos", {}).get(nome, nome),
                      part=sigla.get(fs[-1]["partido"], "?") if fs else "?", votos=ps[0][2]["votos_recebidos"] or 0,
                      ini=min(a for a, _, _ in ps), mesa=mesa.get(pid, ""), P=fr["P"], A=fr["A"], F=fr["F"],
                      email=(p.get("email") or "").strip(), tel=(p.get("telefone") or "").strip(), whats="",
                      vs=vc["Sim"], vn=vc["Não"], va=vc["Abstenção"], naos=naos, cat={k: 0 for k in "bchlo"},
                      foto=foto(p), url=f"{BASE}/parlamentar/{pid}"))
    V.sort(key=lambda x: nm(x["ap"]))
    idx = {int(v["id"]): n for n, v in enumerate(V)}

    # autoria: vereador entra na conta de cada um; Prefeitura, Mesa e comissões são contadas à parte
    tipo_parl = {t["id"] for t in c["tipoautor"] if "parlamentar" in nm(t["descricao"]) and "bancada" not in nm(t["descricao"])}
    aut = {a["id"]: a for a in c["autores"]}
    L, fora = [], collections.Counter()
    for m in c["mats"]:
        quem = [aut[a] for a in m["autores"] if a in aut]
        a_ = sorted({idx[a["object_id"]] for a in quem if a["tipo"] in tipo_parl and a["object_id"] in idx})
        if not a_:
            txt = nm(" ".join((a["nome"] or "") + " " + (a["cargo"] or "") for a in quem))
            fora["prefeitura" if re.search(r"prefeit|executivo", txt) else "outros"] += 1
            continue
        g = grupo(tipos[m["tipo"]]["descricao"], m["ementa"])
        e = " ".join(re.sub(r"^[\s•*\-–“\"']+", "", m["ementa"]).split())
        L.append(dict(i=str(m["id"]), t=cod(m), e=e, d=m["data_apresentacao"].replace("-", ""), c=g,
                      th=assunto(g, e), r=m.get("resultado") or "", a=a_, m=1))
    L.sort(key=lambda x: x["d"], reverse=True)
    for it in L:
        for a in it["a"]:
            V[a]["cat"][it["c"]] += 1

    # pedidos repetidos: mesma rua + mesmo assunto, em 3 datas ou mais
    grupos = collections.defaultdict(list)
    for n, it in enumerate(L):
        r_ = rua(it["e"]) if it["c"] == "b" and it["th"] else None
        if r_:
            grupos[(nm(r_), it["th"])].append((n, r_))
    rep_ = []
    for (_, th), lst in grupos.items():
        datas = sorted({L[n]["d"] for n, _ in lst})
        if len(datas) >= 3:
            rep_.append(dict(r=collections.Counter(r for _, r in lst).most_common(1)[0][0], b="", th=th, n=len(lst),
                             a=len({a for n, _ in lst for a in L[n]["a"]}), d0=datas[0], d1=datas[-1], ids=[n for n, _ in lst]))
    rep_.sort(key=lambda x: (-x["n"], x["r"]))

    bc, disp = collections.Counter(), {}
    for it in L:
        for k, nome in {nm(lugar(mt)): lugar(mt) for mt in RX_BAIRRO.finditer(it["e"])}.items():
            bc[k] += 1
            disp.setdefault(k, nome)
    minimo = 8 if len(L) > 3000 else 3 if len(L) > 300 else 1
    top = [(disp[k], n) for k, n in bc.most_common(200) if n >= minimo]

    pub = {k: CFG.get(k, "") for k in ("nome_do_site", "frase", "cidade", "uf", "endereco_do_site", "responsavel", "satira")}
    D = dict(cfg={**pub, "base": BASE}, ger=HOJE, gerh=AGORA.isoformat(timespec="minutes"), posse=ini, rep=rep_[:300],
             ult=valid[-1]["data_inicio"] if valid else "", sess=[dict(d=s["data_inicio"]) for s in valid],
             semreg=[dict(d=s["data_inicio"]) for s in semreg], semjust=not just, nvot=len(vot), unan=unan, v=V, fora=dict(fora),
             items=[[it["i"], it["t"], it["e"], it["d"], it["c"], it["r"], it["a"], it["m"], it["th"]] for it in L],
             catot=dict(collections.Counter(it["c"] for it in L)), bairros=[b for b, _ in top], bairrosn=[n for _, n in top],
             sal=dict(v=CFG.get("salario_mensal") or 0, lei=CFG.get("lei_do_salario", ""), u=CFG.get("link_da_lei", ""), obs=CFG.get("obs_salario", "")))
    resumo = dict(data=HOJE, vereadores=len(V), propostas=len(L), sessoes=len(valid), votacoes=len(vot), ultima_sessao=D["ult"])
    return D, resumo


def nota(r):
    """A cidade serve? Três perguntas simples."""
    ok = [("vereadores cadastrados", r["vereadores"] >= 9), ("sessões com presença", r["sessoes"] >= 10),
          ("propostas com autor", r["propostas"] >= 20), ("votos nominais (bom ter, não é obrigatório)", r["votacoes"] >= 1)]
    for t, v in ok:
        print(("  SIM  " if v else "  NÃO  ") + t)
    print("RESULTADO:", "esta cidade SERVE." if all(v for _, v in ok[:3]) else "esta cidade ainda NÃO serve.")


def conferir(D, novo):
    """Trava de segurança: se algo estiver estranho, para aqui e nada é publicado."""
    erros = []
    if novo["vereadores"] < 9:
        erros.append(f"só {novo['vereadores']} vereadores (o mínimo por lei é 9)")
    if not novo["sessoes"] or not novo["propostas"]:
        erros.append("nenhuma sessão com presença ou nenhuma proposta")
    aceitar = os.environ.get("ACEITAR_QUEDA", "").lower() == "true"
    arq = os.path.join(SITE, "resumo.json")
    if os.path.exists(arq):
        ant = json.load(open(arq))
        for k in ("propostas", "sessoes", "votacoes"):
            if novo[k] < ant[k] * .98 - 1:
                msg = f"{k} caiu de {ant[k]} para {novo[k]}"
                print("QUEDA ACEITA NA MÃO:", msg) if aceitar else erros.append(msg)
    if erros:
        sys.exit("COLETA REJEITADA, site mantido como estava:\n - " + "\n - ".join(erros) +
                 "\nSe a Câmara apagou esses dados de verdade: Actions > Atualizar o site > Run workflow, marcando \"aceitar queda\".")


if __name__ == "__main__":
    print(f"Lendo {BASE}", flush=True)
    D, resumo = montar(coletar())
    print(resumo)
    nota(resumo)
    print(f"Tempo de coleta: {round((time.time() - INICIO) / 60)} min, {LEITURAS} leituras", flush=True)
    if "--testar" not in sys.argv:
        conferir(D, resumo)
        os.makedirs(SITE, exist_ok=True)
        s = json.dumps(D, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
        open(os.path.join(SITE, "dados.js"), "w", encoding="utf-8").write("window.RX=" + s + ";")
        json.dump(resumo, open(os.path.join(SITE, "resumo.json"), "w"), ensure_ascii=False, indent=1)
        print("PUBLICADO.")
