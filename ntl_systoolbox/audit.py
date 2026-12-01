"""Module Audit d'obsolescence : scan, dates de fin de vie, rapport.

Source des dates : https://endoflife.date (date de consultation dans chaque résultat).
"""

import csv
import html
import ipaddress
import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime

from .config import ErreurConfig
from .resultat import AVERTISSEMENT, CRITIQUE, INCONNU, OK

API = "https://endoflife.date/api/"
NON_SUPPORTE, BIENTOT, SUPPORTE, STATUT_INCONNU = "Non supporté", "Bientôt non supporté", "Supporté", "Inconnu"
CODES = {NON_SUPPORTE: CRITIQUE, BIENTOT: AVERTISSEMENT, SUPPORTE: OK, STATUT_INCONNU: INCONNU}
ORDRE = [NON_SUPPORTE, BIENTOT, STATUT_INCONNU, SUPPORTE]

# Nom courant -> identifiant endoflife.date. Le premier qui correspond est retenu.
ALIAS = [
    (r"windows\s*server", "windows-server"), (r"windows", "windows"), (r"ubuntu", "ubuntu"), (r"debian", "debian"),
    (r"centos\s*stream", "centos-stream"), (r"centos", "centos"), (r"red\s*hat|rhel", "rhel"),
    (r"esxi", "esxi"), (r"fortios", "fortios"), (r"mysql", "mysql"), (r"zabbix", "zabbix"),
]


# ---- Dates de fin de vie -----------------------------------------------------

def identifiant(os_):
    """« Windows Server 2016 » -> « windows-server »."""
    t = os_.strip().lower()
    for motif, ident in ALIAS:
        if re.search(motif, t):
            return ident
    return re.sub(r"[^a-z0-9-]", "", re.sub(r"\s+", "-", t))


def cycles(conf, ident):
    """Versions d'un OS : API, sinon dernière copie locale. Renvoie (liste, date, en_ligne)."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,60}", ident):
        raise ErreurConfig(f"OS invalide : {ident!r}")
    cache = os.path.join(conf["sorties"]["dossier"], "cache", ident + ".json")
    try:
        req = urllib.request.Request(API + ident + ".json", headers={"User-Agent": "NTL-SysToolbox"})
        with urllib.request.urlopen(req, timeout=conf["reseau"]["delai_s"]) as r:
            liste = json.load(r)
        jour = date.today().isoformat()
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        with open(cache + ".part", "w", encoding="utf-8") as f:
            json.dump({"date": jour, "cycles": liste}, f)
        os.replace(cache + ".part", cache)
        return liste, jour, True
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return [], date.today().isoformat(), True  # OS inconnu de la source
    except (OSError, ValueError):
        pass
    try:
        with open(cache, encoding="utf-8") as f:
            d = json.load(f)
        return d["cycles"], d["date"], False
    except (OSError, ValueError, KeyError):
        raise ConnectionError("endoflife.date injoignable et aucune copie locale") from None


def statut(cycle, aujourdhui, bientot_jours):
    """Statut d'une version. eol vaut une date, true (terminé) ou false (pas de date)."""
    eol = cycle.get("eol")
    if eol is True:
        return NON_SUPPORTE
    if eol is False:
        return SUPPORTE
    try:
        reste = (date.fromisoformat(eol) - aujourdhui).days
    except (TypeError, ValueError):
        return STATUT_INCONNU
    return NON_SUPPORTE if reste < 0 else BIENTOT if reste <= bientot_jours else SUPPORTE


def normaliser(version, os_=""):
    """« 2012 R2 » -> « 2012-r2 », « 10 22H2 » -> « 10-22h2 »."""
    t = version.strip().lower()
    # La version est parfois collée au nom : « Windows 10 22H2 », « Ubuntu 20.04.6 LTS ».
    t = re.sub(r"^(microsoft |vmware |windows server |windows |ubuntu |debian |centos |esxi )+", "", t)
    t = re.sub(r"\b(lts|standard|datacenter|pro|professionnel|entreprise|enterprise|evaluation)\b", "", t)
    return re.sub(r"[\s_]+", "-", t.strip())


def rapprocher(liste, version):
    """Cycles qui correspondent à une version : exact, préfixe (20.04.6 -> 20.04) ou variantes."""
    v = normaliser(version)
    if not v:
        return []
    exact = [c for c in liste if str(c["cycle"]).lower() == v]
    if exact:
        return exact
    # Version plus précise que le cycle : 20.04.6 -> 20.04, 8.4.13 -> 8.4
    prefixe = [c for c in liste if v.startswith(str(c["cycle"]).lower() + ".")]
    if prefixe:
        return [max(prefixe, key=lambda c: len(str(c["cycle"])))]
    # Version moins précise que les cycles : 7 -> 7-sp1, 10 -> toutes les 10-...
    return [c for c in liste if str(c["cycle"]).lower().startswith(v + "-")]


def evaluer(conf, os_, version, aujourdhui=None, source=cycles):
    """Statut d'un composant à partir de son OS et de sa version."""
    jour = aujourdhui or date.today()
    r = {"os": os_, "version": version, "eol": "", "statut": STATUT_INCONNU, "detail": "", "source": ""}
    if not os_.strip():
        return {**r, "detail": "OS absent"}
    liste, quand, en_ligne = source(conf, identifiant(os_))
    r["source"] = f"endoflife.date, {quand}" + ("" if en_ligne else " (copie locale)")
    if not liste:
        return {**r, "detail": "OS inconnu de la source"}
    bientot = conf["audit"]["bientot_jours"]
    if not version.strip():
        finis = all(statut(c, jour, bientot) == NON_SUPPORTE for c in liste)
        return {**r, "detail": "version absente" + (" ; toutes les versions connues sont terminées" if finis else "")}
    trouves = rapprocher(liste, version)
    if not trouves:
        return {**r, "detail": "version inconnue de la source"}
    statuts = {statut(c, jour, bientot) for c in trouves}
    dates = sorted({str(c.get("eol")) for c in trouves})
    r["eol"] = dates[0] if len(dates) == 1 else f"{dates[0]} à {dates[-1]}"
    if len(statuts) > 1:
        return {**r, "detail": "édition à préciser : " + ", ".join(str(c["cycle"]) for c in trouves[:6])}
    r["statut"] = statuts.pop()
    etendu = trouves[0].get("extendedSupport")
    if r["statut"] == NON_SUPPORTE and isinstance(etendu, str) and etendu > jour.isoformat():
        r["detail"] = f"support étendu payant jusqu'au {etendu}"
    return r


def versions_os(conf, res, os=None):
    """Liste toutes les versions d'un OS et leur date de fin de vie."""
    if not os:
        raise ErreurConfig("OS obligatoire")
    ident = identifiant(os)
    res.cible = ident
    liste, quand, en_ligne = cycles(conf, ident)
    if not liste:
        res.ajouter("OS", INCONNU, "inconnu de endoflife.date")
        return
    if not en_ligne:
        res.ajouter("source", AVERTISSEMENT, f"hors ligne, copie du {quand}")
    lignes = [{"version": str(c["cycle"]), "eol": str(c.get("eol")), "etendu": str(c.get("extendedSupport", "")),
               "statut": statut(c, date.today(), conf["audit"]["bientot_jours"])} for c in liste]
    res.donnees.update(os=ident, consulte_le=quand, versions=lignes)
    # Une liste de versions n'est pas une alerte : le code retour reste OK.
    for l in lignes:
        res.ajouter(l["version"], OK, f"fin de support {l['eol']} - {l['statut']}", l["statut"])


# ---- CSV et rapport ----------------------------------------------------------

COLONNES = {"nom": ("nom", "name", "composant", "hote", "hôte", "hostname"), "ip": ("ip", "adresse", "adresse ip"),
            "os": ("os", "systeme", "système", "produit"), "version": ("version", "version os", "version_os")}


def lire_csv(chemin):
    with open(chemin, encoding="utf-8-sig", newline="") as f:
        texte = f.read()
    entete = texte.split("\n", 1)[0]
    lecteur = csv.DictReader(texte.splitlines(), delimiter=";" if entete.count(";") >= entete.count(",") else ",")
    noms = {(c or "").strip().lower(): c for c in lecteur.fieldnames or []}
    corr = {cle: next((noms[a] for a in alias if a in noms), None) for cle, alias in COLONNES.items()}
    if not corr["os"]:
        raise ErreurConfig("colonne « os » absente du CSV (attendu : nom;ip;os;version)")
    lignes = []
    for ligne in lecteur:
        d = {cle: (ligne.get(col) or "").strip() if col else "" for cle, col in corr.items()}
        if any(d.values()):
            lignes.append(d)
    return lignes


def depuis_csv(conf, res, fichier=None):
    """Évalue chaque ligne d'un CSV et produit un rapport HTML et CSV."""
    if not fichier:
        raise ErreurConfig("fichier CSV obligatoire")
    res.cible = fichier
    try:
        composants = lire_csv(fichier)
    except (OSError, UnicodeDecodeError) as e:
        raise ErreurConfig(f"CSV illisible : {e}") from e
    if not composants:
        raise ErreurConfig("CSV sans composant")
    memoire = {}

    def source(c, ident):
        if ident not in memoire:
            memoire[ident] = cycles(c, ident)
        return memoire[ident]

    lignes = []
    for d in composants:
        try:
            e = evaluer(conf, d["os"], d["version"], source=source)
        except (ConnectionError, ErreurConfig) as err:
            e = {"os": d["os"], "version": d["version"], "eol": "", "statut": STATUT_INCONNU, "detail": str(err), "source": ""}
        lignes.append({**d, **e})
    lignes.sort(key=lambda l: (ORDRE.index(l["statut"]), l["nom"]))
    for l in lignes:
        res.ajouter(l["nom"] or l["ip"] or l["os"], CODES[l["statut"]],
                    " ".join(f"{l['os']} {l['version']} - {l['statut']}".split()) + (f" ({l['eol']})" if l["eol"] else "")
                    + (f", {l['detail']}" if l["detail"] else ""), l["statut"])
    synthese = {s: sum(l["statut"] == s for l in lignes) for s in ORDRE}
    res.donnees.update(synthese=synthese, composants=lignes)
    dossier = conf["sorties"]["rapports"]
    os.makedirs(dossier, exist_ok=True)
    base = os.path.join(dossier, f"audit_{datetime.now():%Y-%m-%d_%H%M%S}")
    with open(base + ".html", "w", encoding="utf-8") as f:
        f.write(rapport_html(lignes, synthese, fichier, conf, res.debut))
    with open(base + ".csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        cles = ["nom", "ip", "os", "version", "eol", "statut", "detail", "source"]
        w.writerow(cles)
        w.writerows([[l[c] for c in cles] for l in lignes])
    res.fichiers += [base + ".html", base + ".csv"]


def rapport_html(lignes, synthese, fichier, conf, quand):
    from . import __version__
    e = lambda t: html.escape(str(t))
    classe = {NON_SUPPORTE: "ko", BIENTOT: "bientot", SUPPORTE: "ok", STATUT_INCONNU: "inc"}
    corps = "\n".join(
        f"<tr><td>{e(l['nom'])}</td><td>{e(l['ip'])}</td><td>{e(l['os'])}</td><td>{e(l['version'])}</td>"
        f"<td>{e(l['eol'])}</td><td class='{classe[l['statut']]}'>{e(l['statut'])}</td><td>{e(l['detail'])}</td></tr>" for l in lignes)
    total = "".join(f"<li class='{classe[s]}'><b>{n}</b> {e(s)}</li>" for s, n in synthese.items())
    return f"""<!doctype html>
<html lang="fr"><head><meta charset="utf-8"><title>Audit d'obsolescence</title><style>
body{{font:15px/1.5 "Segoe UI",sans-serif;margin:2rem auto;max-width:1100px;padding:0 1rem;color:#1c2530}}
table{{border-collapse:collapse;width:100%}}th,td{{border:1px solid #c9d3dc;padding:.4rem .6rem;text-align:left;vertical-align:top}}
th{{background:#0f3d5c;color:#fff}}ul{{list-style:none;padding:0;display:flex;gap:.6rem;flex-wrap:wrap}}li{{padding:.4rem .8rem}}
.ko{{background:#f4b6a6}}.bientot{{background:#fff2cc}}.ok{{background:#e2f0d9}}.inc{{background:#e7e6e6}}</style></head><body>
<h1>Audit d'obsolescence</h1>
<p>Généré le {quand:%d/%m/%Y à %H:%M:%S} par NTL-SysToolbox {e(__version__)}. Entrée : {e(os.path.basename(fichier))}.
Source des dates : endoflife.date. « Bientôt » : fin de support dans {conf['audit']['bientot_jours']} jours ou moins.</p>
<ul>{total}</ul>
<table><thead><tr><th>Composant</th><th>IP</th><th>OS</th><th>Version</th><th>Fin de support</th><th>Statut</th><th>Remarque</th></tr></thead>
<tbody>
{corps}
</tbody></table>
<p>« Inconnu » : version absente ou à préciser ; elle n'est jamais devinée.</p>
</body></html>
"""


# ---- Scan réseau -------------------------------------------------------------

def cibles_valides(texte, maximum):
    """Vérifie plages et IP, et refuse une plage trop grande."""
    resultat, total = [], 0
    for morceau in re.split(r"[,\s]+", texte.strip()):
        if not morceau:
            continue
        try:
            reseau = ipaddress.ip_network(morceau, strict=False)
        except ValueError:
            raise ErreurConfig(f"plage ou adresse invalide : {morceau}") from None
        total += reseau.num_addresses
        resultat.append(str(reseau.network_address) if reseau.num_addresses == 1 else str(reseau))
    if not resultat:
        raise ErreurConfig("aucune cible")
    if total > maximum:
        raise ErreurConfig(f"{total} adresses : plus que la limite audit.max_adresses ({maximum})")
    return resultat


def _admin():
    if os.name == "nt":
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    return os.geteuid() == 0


def _nmap(conf):
    chemin = shutil.which(conf["audit"]["nmap"])
    if not chemin and os.name == "nt":
        autre = r"C:\Program Files (x86)\Nmap\nmap.exe"
        chemin = autre if os.path.exists(autre) else None
    if not chemin:
        raise ErreurConfig("nmap introuvable : installez-le ou renseignez audit.nmap")
    return chemin


def deviner_os(services, nmap_os):
    """OS probable : (nom, version, confiance, indice). Les bannières priment sur l'empreinte TCP."""
    texte = " ".join(services)
    m = re.search(r"Debian[ -]?\S*deb(\d+)", texte)
    if m:
        return "Debian", m.group(1), "haute", "bannière SSH"
    for nom in ("Ubuntu", "Debian"):
        if nom in texte:
            return nom, "", "moyenne", "bannière SSH"
    for nom, precision in nmap_os:
        m = re.search(r"Windows Server (\d{4}(?: R2)?)", nom)
        if m and ("Windows" in texte):
            return "Windows Server", m.group(1), "moyenne" if precision >= 95 else "faible", f"nmap {precision} %"
    if "Windows" in texte:
        return "Windows", "", "moyenne", "services Windows"
    if nmap_os:
        nom, precision = nmap_os[0]
        return nom, "", "faible", f"nmap {precision} %"
    return "", "", "aucune", "aucun indice"


def lire_nmap(xml):
    """Transforme le XML de nmap en liste de composants."""
    trouves = []
    for h in ET.fromstring(xml).findall("host"):
        etat = h.find("status")
        if etat is None or etat.get("state") != "up":
            continue
        ip = next((a.get("addr") for a in h.findall("address") if a.get("addrtype") in ("ipv4", "ipv6")), "")
        nom = h.find("hostnames/hostname")
        ports, services = [], []
        for p in h.findall("ports/port"):
            if p.find("state") is None or p.find("state").get("state") != "open":
                continue
            s = p.find("service")
            attr = s.attrib if s is not None else {}
            ports.append(f"{p.get('portid')}/{p.get('protocol')}")
            services.append(" ".join(filter(None, (attr.get("product"), attr.get("version"), attr.get("extrainfo"), attr.get("ostype")))))
        osm = sorted(((o.get("name"), int(o.get("accuracy"))) for o in h.findall("os/osmatch")), key=lambda t: -t[1])
        os_, version, confiance, indice = deviner_os(services, osm)
        trouves.append({"ip": ip, "nom": nom.get("name") if nom is not None else "", "os": os_, "version": version,
                        "confiance": confiance, "indice": indice, "ports": ports})
    return trouves


def scan(conf, res, cibles=None):
    """Liste les machines d'une plage et leur OS probable."""
    liste = cibles_valides(cibles or ",".join(conf["audit"]["cibles"]), conf["audit"]["max_adresses"])
    res.cible = ",".join(liste)
    commande = [_nmap(conf), "-sV", "--version-light", "-T4", "--host-timeout", "180s", "-oX", "-"]
    if _admin():
        commande += ["-O", "--osscan-guess"]
    else:
        res.donnees["limite"] = "sans droits administrateur : OS déduit des services seulement"
        commande.append("-sT")
    # Les cibles sont validées ; « -- » empêche toute interprétation comme option.
    p = subprocess.run(commande + ["--"] + liste, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=3600)
    if p.returncode != 0:
        raise RuntimeError("nmap : " + (p.stderr.strip().splitlines() or ["échec"])[-1][:160])
    trouves = lire_nmap(p.stdout)
    for t in trouves:
        os_ = f"{t['os']} {t['version']}".strip() or "OS inconnu"
        res.ajouter(t["ip"], OK, f"{t['nom'] or '-'} | {os_} (confiance {t['confiance']}) | {len(t['ports'])} port(s)", os_)
    if not trouves:
        res.ajouter("scan", AVERTISSEMENT, "aucune machine trouvée")
    res.donnees["composants"] = trouves
    dossier = conf["sorties"]["rapports"]
    os.makedirs(dossier, exist_ok=True)
    chemin = os.path.join(dossier, f"scan_{datetime.now():%Y-%m-%d_%H%M%S}.csv")
    with open(chemin, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["nom", "ip", "os", "version", "confiance", "ports"])
        w.writerows([[t["nom"], t["ip"], t["os"], t["version"], t["confiance"], " ".join(t["ports"])] for t in trouves])
    res.fichiers.append(chemin)
