"""Module Diagnostic : AD/DNS, MySQL, fiche Windows et fiche Linux."""

import json
import os
import re
import socket
import time

from .config import ErreurConfig, exiger, secret
from .resultat import AVERTISSEMENT, CRITIQUE, INCONNU, OK, seuil

SERVICES_AD = ("NTDS", "DNS", "Netlogon", "Kdc")
GO = 1024 ** 3


def _liste(texte, defaut):
    return [v.strip() for v in texte.split(",") if v.strip()] if texte else list(defaut)


def _duree(secondes):
    j, reste = divmod(int(secondes), 86400)
    return f"{j} j {reste // 3600} h {reste % 3600 // 60} min"


# ---- AD et DNS ---------------------------------------------------------------

def ad_dns(conf, res, controleurs=None, nom_dns=None):
    """Vérifie LDAP, DNS et, si un compte est fourni, les services de chaque contrôleur."""
    dcs = _liste(controleurs, conf["ad"]["controleurs"])
    if not dcs:
        raise ErreurConfig("ad.controleurs n'est pas renseigné (variable NTL_DC_HOSTS)")
    nom_dns = nom_dns or exiger(conf, "ad", "nom_dns_test")
    res.cible = ",".join(dcs)
    for dc in dcs:
        _ldap(conf, res, dc)
        _dns(conf, res, dc, nom_dns)
        if conf["winrm"]["utilisateur"] and conf["secrets"].get("winrm"):
            _services(conf, res, dc)
        else:
            res.donnees.setdefault("non_verifie", []).append(f"services de {dc} : pas de compte WinRM")


def _ldap(conf, res, dc):
    import ldap3
    delai = conf["reseau"]["delai_s"]
    try:
        serveur = ldap3.Server(dc, port=389, connect_timeout=delai, get_info=ldap3.DSA)
        with ldap3.Connection(serveur, receive_timeout=delai, auto_bind=True):
            infos = serveur.info.other if serveur.info else {}
    except Exception as e:
        return res.ajouter(f"LDAP {dc}", CRITIQUE, f"annuaire injoignable ({type(e).__name__})")
    lire = lambda cle: (infos.get(cle) or [""])[0]
    domaine = lire("defaultNamingContext")
    attendu = ",".join("DC=" + p for p in conf["ad"]["domaine"].split(".")) if conf["ad"]["domaine"] else ""
    if attendu and domaine.lower() != attendu.lower():
        return res.ajouter(f"LDAP {dc}", CRITIQUE, f"domaine inattendu : {domaine}", domaine)
    if lire("isSynchronized").upper() == "FALSE":
        return res.ajouter(f"LDAP {dc}", AVERTISSEMENT, f"{domaine}, annuaire non synchronisé", domaine)
    return res.ajouter(f"LDAP {dc}", OK, f"annuaire {domaine} disponible", domaine)


def _dns(conf, res, dc, nom):
    import dns.exception
    import dns.resolver
    r = dns.resolver.Resolver(configure=False)
    try:
        r.nameservers = [socket.gethostbyname(dc)]
    except OSError:
        return res.ajouter(f"DNS {dc}", CRITIQUE, "adresse du contrôleur introuvable")
    r.lifetime = r.timeout = min(5, conf["reseau"]["delai_s"])
    questions = [("A", nom)]
    if conf["ad"]["domaine"]:
        questions.append(("SRV", f"_ldap._tcp.dc._msdcs.{conf['ad']['domaine']}"))
    for genre, q in questions:
        try:
            rep = sorted(str(x) for x in r.resolve(q, genre))
            res.ajouter(f"DNS {dc} {genre}", OK, f"{q} -> {', '.join(rep)}", rep)
        except Exception as e:
            res.ajouter(f"DNS {dc} {genre}", CRITIQUE, f"{q} non résolu ({type(e).__name__})")
            if isinstance(e, dns.exception.Timeout):
                return  # serveur muet : inutile d'attendre une seconde fois


def _services(conf, res, dc):
    script = ("@(" + ",".join(f"'{s}'" for s in SERVICES_AD) + ") | ForEach-Object { "
              "$s = Get-Service $_ -ErrorAction SilentlyContinue; "
              "@{ nom = $_; etat = $(if ($s) { \"$($s.Status)\" } else { '' }) } } | ConvertTo-Json -Compress")
    try:
        etats = _powershell(conf, dc, script)
    except Exception as e:
        return res.ajouter(f"Services {dc}", INCONNU, f"WinRM : {_court(e)}")
    for s in etats:
        if not s["etat"]:
            res.ajouter(f"Service {s['nom']} {dc}", INCONNU, "introuvable ou droit de lecture manquant")
        else:
            res.ajouter(f"Service {s['nom']} {dc}", OK if s["etat"] == "Running" else CRITIQUE, s["etat"], s["etat"])


# ---- Windows -----------------------------------------------------------------

FICHE_WINDOWS = r"""
$ErrorActionPreference = 'Stop'
$o = Get-CimInstance Win32_OperatingSystem
$c = (Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor | Where-Object Name -eq '_Total').PercentProcessorTime
$d = @(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object { @{ nom = $_.DeviceID; total = [int64]$_.Size; libre = [int64]$_.FreeSpace } })
@{ nom = $o.CSName; os = $o.Caption; version = $o.Version; uptime_s = [int64]((Get-Date) - $o.LastBootUpTime).TotalSeconds;
   cpu = [double]$c; ram_total = [int64]$o.TotalVisibleMemorySize * 1024; ram_libre = [int64]$o.FreePhysicalMemory * 1024; disques = $d } | ConvertTo-Json -Depth 4 -Compress
"""


def _powershell(conf, hote, script):
    """Exécute un script en PSRP. (pywinrm est refusé aux comptes non administrateurs.)"""
    from pypsrp.client import Client
    tls = conf["winrm"]["tls"]
    with Client(hote, username=exiger(conf, "winrm", "utilisateur"), password=secret(conf, "winrm"),
                port=conf["winrm"]["port"], ssl=tls, auth="ntlm",
                # En HTTP, les messages sont chiffrés par NTLM.
                encryption="auto" if tls else "always",
                connection_timeout=conf["reseau"]["delai_s"]) as c:
        sortie, flux, erreur = c.execute_ps(script)
    if erreur:
        raise RuntimeError(str(flux.error[0]) if flux.error else "erreur PowerShell")
    donnees = json.loads(sortie)
    return donnees


def _court(e):
    return (str(e).strip().splitlines() or [type(e).__name__])[0][:160]


def windows(conf, res, hote=None):
    """Version, uptime, CPU, RAM et disques d'un serveur Windows."""
    hote = hote or (conf["ad"]["controleurs"] or [""])[0]
    if not hote:
        raise ErreurConfig("serveur Windows non précisé")
    res.cible = hote
    try:
        f = _powershell(conf, hote, FICHE_WINDOWS)
    except ErreurConfig:
        raise
    except Exception as e:
        res.ajouter("connexion", CRITIQUE if not _port(hote, conf["winrm"]["port"], conf) else INCONNU, _court(e))
        return
    disques = f["disques"] if isinstance(f["disques"], list) else [f["disques"]]
    _fiche(conf, res, f["nom"], f"{f['os']} ({f['version']})", f["uptime_s"], f["cpu"],
           f["ram_total"], f["ram_libre"], [(d["nom"], d["total"], d["libre"]) for d in disques])


def _port(hote, port, conf):
    try:
        socket.create_connection((hote, port), conf["reseau"]["delai_s"]).close()
        return True
    except OSError:
        return False


def _fiche(conf, res, nom, os_, uptime, cpu, ram_total, ram_libre, disques):
    """Partie commune aux fiches Windows et Linux."""
    s = conf["seuils"]
    res.ajouter("système", OK, f"{nom}, {os_}", os_)
    res.ajouter("uptime", OK, _duree(uptime), int(uptime))
    res.ajouter("CPU", seuil(cpu, *s["cpu"]), f"{cpu:.0f} %", round(cpu, 1))
    ram = 100 * (1 - ram_libre / ram_total) if ram_total else 0
    res.ajouter("RAM", seuil(ram, *s["ram"]), f"{ram:.0f} % de {ram_total / GO:.1f} Go", round(ram, 1))
    for d, total, libre in disques:
        if total:
            p = 100 * (1 - libre / total)
            res.ajouter(f"disque {d}", seuil(p, *s["disque"]), f"{p:.0f} % de {total / GO:.1f} Go", round(p, 1))
    res.donnees.update(nom=nom, os=os_, uptime_s=int(uptime))


# ---- Linux -------------------------------------------------------------------

# Une seule commande, en lecture : deux mesures du CPU à une seconde d'écart.
FICHE_LINUX = ("export LC_ALL=C; hostname; echo ---; cat /etc/os-release; echo ---; cat /proc/uptime; echo ---; "
               "grep '^cpu ' /proc/stat; sleep 1; grep '^cpu ' /proc/stat; echo ---; cat /proc/meminfo; echo ---; "
               "df -P -B1 -x tmpfs -x devtmpfs -x overlay -x squashfs -x efivarfs")


def analyser_linux(texte):
    """Transforme la sortie de FICHE_LINUX en valeurs."""
    nom, release, up, stat, mem, df = [b.strip("\n") for b in texte.split("---\n")]
    r = dict(re.findall(r'^(\w+)="?([^"\n]*)"?$', release, re.M))
    a, b = [[int(v) for v in l.split()[1:9]] for l in stat.splitlines()]
    total = sum(b) - sum(a)
    inactif = (b[3] + b[4]) - (a[3] + a[4])  # idle + iowait
    m = {k: int(v) * 1024 for k, v in re.findall(r"^(\w+):\s+(\d+) kB$", mem, re.M)}
    disques = []
    for l in df.splitlines()[1:]:
        c = l.split()
        utilise, libre = int(c[2]), int(c[3])
        disques.append((" ".join(c[5:]), utilise + libre, libre))
    return {"nom": nom, "os": r.get("PRETTY_NAME", "Linux"), "uptime": float(up.split()[0]),
            "cpu": 100 * (1 - inactif / total) if total > 0 else 0.0,
            "ram_total": m["MemTotal"], "ram_libre": m.get("MemAvailable", m["MemFree"]), "disques": disques}


def linux(conf, res, hote=None):
    """Version, uptime, CPU, RAM et disques d'un serveur Linux, par SSH."""
    import paramiko
    hote = hote or (conf["ssh"]["serveurs"] or [""])[0]
    if not hote:
        raise ErreurConfig("serveur Linux non précisé (variable NTL_LINUX_HOSTS)")
    res.cible = hote
    utilisateur, delai = exiger(conf, "ssh", "utilisateur"), conf["reseau"]["delai_s"]
    cle = os.path.expanduser(conf["ssh"]["cle"]) or None
    c = paramiko.SSHClient()
    c.load_system_host_keys()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy() if conf["ssh"]["accepter_nouvelles_cles"]
                                  else paramiko.RejectPolicy())
    try:
        c.connect(hote, conf["ssh"]["port"], utilisateur, key_filename=cle, timeout=delai,
                  banner_timeout=delai, auth_timeout=delai)
        _, sortie, _ = c.exec_command(FICHE_LINUX, timeout=delai + 5)
        texte = sortie.read().decode("utf-8", "replace")
        f = analyser_linux(texte)
    except paramiko.AuthenticationException:
        res.ajouter("connexion", INCONNU, "clé SSH refusée")
        return
    except paramiko.SSHException as e:
        res.ajouter("connexion", INCONNU, _court(e))
        return
    except OSError as e:
        res.ajouter("connexion", CRITIQUE, _court(e))
        return
    except (ValueError, KeyError, IndexError) as e:
        res.ajouter("lecture", INCONNU, f"réponse inattendue ({type(e).__name__})")
        return
    finally:
        c.close()
    _fiche(conf, res, f["nom"], f["os"], f["uptime"], f["cpu"], f["ram_total"], f["ram_libre"], f["disques"])
    if "Ubuntu" not in f["os"]:
        res.donnees["remarque"] = "le système n'est pas Ubuntu"


# ---- MySQL -------------------------------------------------------------------

def connexion_mysql(conf, base=None, **options):
    """Connexion commune au diagnostic et à la sauvegarde."""
    import ssl

    import pymysql
    contexte = None
    if conf["mysql"]["tls"]:
        ca = os.path.expanduser(conf["mysql"]["ca"])
        contexte = ssl.create_default_context(cafile=ca or None)
        contexte.check_hostname = False  # le certificat généré par MySQL ne contient pas l'adresse
        if not ca:
            contexte.verify_mode = ssl.CERT_NONE  # chiffré, mais serveur non vérifié
    delai = conf["reseau"]["delai_s"]
    return pymysql.connect(host=exiger(conf, "mysql", "hote"), port=conf["mysql"]["port"],
                           user=exiger(conf, "mysql", "utilisateur"), password=secret(conf, "mysql"),
                           database=base or conf["mysql"]["base"], charset="utf8mb4", connect_timeout=delai,
                           ssl=contexte, **options)


def mysql(conf, res, base=None):
    """Connexion, requête, charge et présence des tables."""
    import pymysql
    base = base or conf["mysql"]["base"]
    res.cible = f"{conf['mysql']['hote']}/{base}"
    t = time.monotonic()
    try:
        cx = connexion_mysql(conf, base, read_timeout=conf["reseau"]["delai_s"])
    except pymysql.err.OperationalError as e:
        code = e.args[0] if e.args else 0
        # 1044/1045/1049 : le serveur répond mais refuse ; sinon il est injoignable.
        res.ajouter("connexion", INCONNU if code in (1044, 1045) else CRITIQUE, str(e.args[-1])[:160])
        return
    with cx, cx.cursor() as cur:
        ms = round((time.monotonic() - t) * 1000)
        res.ajouter("connexion", OK, f"établie en {ms} ms", ms)
        cur.execute("SELECT VERSION()")
        res.donnees["version"] = cur.fetchone()[0]
        res.ajouter("version", OK, res.donnees["version"], res.donnees["version"])
        cur.execute("SHOW GLOBAL STATUS WHERE Variable_name IN ('Uptime', 'Threads_connected')")
        st = {k: int(v) for k, v in cur.fetchall()}
        cur.execute("SELECT @@max_connections")
        maxi = cur.fetchone()[0]
        res.ajouter("uptime", OK, _duree(st["Uptime"]), st["Uptime"])
        p = 100 * st["Threads_connected"] / maxi
        res.ajouter("connexions", seuil(p, *conf["seuils"]["mysql_connexions"]),
                    f"{st['Threads_connected']} sur {maxi}", round(p, 1))
        cur.execute("SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s AND TABLE_TYPE='BASE TABLE'", (base,))
        tables = sorted(r[0] for r in cur.fetchall())
        res.ajouter("tables", OK if tables else CRITIQUE, f"{len(tables)} : {', '.join(tables)}" if tables else "aucune table", len(tables))
        if tables:
            cur.execute(f"SELECT 1 FROM `{tables[0].replace('`', '``')}` LIMIT 1")
            res.ajouter("lecture", OK, f"table {tables[0]} lisible")
