"""Sauvegarde automatique : cycle complet, rétention, état pour la supervision, test de restauration.

Chaque sauvegarde est un groupe de trois fichiers : .sql, .sql.sha256 et .sql.json (manifeste).
"""

import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timedelta

from . import sauvegarde
from .config import ErreurConfig
from .resultat import AVERTISSEMENT, CRITIQUE, INCONNU, OK, Resultat

NOM = re.compile(r"^(?P<base>[A-Za-z0-9_-]+)_(?P<date>\d{4}-\d{2}-\d{2}_\d{6})\.sql$")


# ---- Liste et rétention ------------------------------------------------------

def lister(dossier, base):
    """Sauvegardes d'une base, de la plus récente à la plus ancienne : [(date, chemin)]."""
    trouvees = []
    for nom in os.listdir(dossier) if os.path.isdir(dossier) else []:
        m = NOM.match(nom)
        if m and m["base"] == re.sub(r"[^A-Za-z0-9_-]", "_", base):
            try:
                trouvees.append((datetime.strptime(m["date"], "%Y-%m-%d_%H%M%S"), os.path.join(dossier, nom)))
            except ValueError:
                continue
    return sorted(trouvees, reverse=True)


def a_garder(dates, maintenant, heures=48, jours=7, semaines=4, mois=6):
    """Dates à conserver : tout sur N heures, puis la dernière de chaque jour, semaine et mois."""
    garde = {d for d in dates if maintenant - d <= timedelta(hours=heures)}
    for nombre, cle in ((jours, lambda d: d.date()), (semaines, lambda d: d.isocalendar()[:2]),
                        (mois, lambda d: (d.year, d.month))):
        vus = []
        for d in sorted(dates, reverse=True):
            if cle(d) not in vus:
                if len(vus) == nombre:
                    break
                vus.append(cle(d))
                garde.add(d)
    if dates:
        garde.add(max(dates))  # la plus récente n'est jamais supprimée
    return garde


def purger(conf, res, base, protegee=None):
    """Supprime les sauvegardes hors rétention (jamais celle qui vient d'être validée)."""
    s = conf["sauvegarde"]
    toutes = lister(conf["sorties"]["sauvegardes"], base)
    garde = a_garder([d for d, _ in toutes], datetime.now(), s["garder_heures"], s["garder_jours"],
                     s["garder_semaines"], s["garder_mois"])
    supprimees = 0
    for d, chemin in toutes:
        if d in garde or chemin == protegee:
            continue
        for fichier in (chemin + ".json", chemin + ".sha256", chemin):  # le .sql en dernier
            if os.path.exists(fichier):
                os.remove(fichier)
        supprimees += 1
    res.ajouter("rétention", OK, f"{len(toutes) - supprimees} gardée(s), {supprimees} supprimée(s)", supprimees)


# ---- État lu par la supervision ----------------------------------------------

def _chemin_etat(conf, quoi):
    return os.path.join(conf["sauvegarde"]["etat"], quoi + ".json")


def ecrire_etat(conf, quoi, donnees):
    """Écrit l'état sans jamais laisser un fichier à moitié écrit. Il ne contient aucune donnée métier."""
    chemin = _chemin_etat(conf, quoi)
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin + ".part", "w", encoding="utf-8") as f:
        json.dump(donnees, f, ensure_ascii=False)
    os.chmod(chemin + ".part", 0o644)
    os.replace(chemin + ".part", chemin)


def _manifeste(chemin):
    with open(chemin + ".json", encoding="utf-8") as f:
        return json.load(f)


def _valide(conf, res, chemin):
    """Vérifie empreinte et fin de fichier, et renvoie le manifeste si tout est bon."""
    v = Resultat("verification")
    sauvegarde.verifier(conf, v, chemin)
    res.controles += v.controles
    if v.code != OK:
        return None
    try:
        m = _manifeste(chemin)
        if m["sha256"] != sauvegarde.empreinte(chemin):
            raise ValueError("empreinte du manifeste")
        datetime.fromisoformat(m["horodatage"])
        return m
    except (OSError, ValueError, KeyError) as e:
        res.ajouter("manifeste", CRITIQUE, f"absent ou incohérent ({e})")
        return None


# ---- Fonctions de l'outil ----------------------------------------------------

def chute(avant, apres, pourcentage):
    """Compare deux sauvegardes : tables disparues ou forte baisse du nombre de lignes."""
    perdues = sorted(set(avant) - set(apres))
    if perdues:
        return "table(s) disparue(s) : " + ", ".join(perdues)
    # Table par table : un total stable peut cacher une table vidée. Les très petites tables sont ignorées.
    baisses = [f"{t} : {apres[t]} lignes au lieu de {n}" for t, n in avant.items()
               if n >= 10 and 100 * (n - apres[t]) / n >= pourcentage]
    return " ; ".join(baisses)


def auto(conf, res, base=None):
    """Cycle complet : sauvegarde, vérification, état, puis rétention."""
    base = base or conf["mysql"]["base"]
    sauvegarde.sql(conf, res, base)
    if res.code in (CRITIQUE, INCONNU) or not res.fichiers:
        return  # échec : on ne supprime rien et l'état garde la dernière réussite
    m = _valide(conf, res, res.fichiers[0])
    if not m:
        return
    alerte = ""
    precedentes = [c for _, c in lister(conf["sorties"]["sauvegardes"], base) if c != res.fichiers[0]]
    if precedentes:
        try:
            alerte = chute(_manifeste(precedentes[0])["tables"], m["tables"], conf["sauvegarde"]["chute_lignes_pct"])
        except (OSError, ValueError, KeyError):
            pass  # précédente illisible : rien à comparer
    if alerte:
        res.ajouter("contenu", AVERTISSEMENT, alerte)
    ecrire_etat(conf, "sauvegarde", {"horodatage": m["horodatage"], "fichier": os.path.basename(res.fichiers[0]),
                                     "lignes": sum(m["tables"].values()), "octets": m["octets"], "alerte": alerte})
    if alerte:
        res.ajouter("rétention", OK, "suspendue : contenu à vérifier")
        return
    purger(conf, res, base, res.fichiers[0])


def controle(conf, res, base=None):
    """Sur la machine de copie : vérifie la sauvegarde la plus récente, met à jour l'état, applique la rétention."""
    base = base or conf["mysql"]["base"]
    toutes = lister(conf["sorties"]["sauvegardes"], base)
    if not toutes:
        res.ajouter("copie", CRITIQUE, "aucune sauvegarde")
        return
    chemin = toutes[0][1]
    res.cible = os.path.basename(chemin)
    m = _valide(conf, res, chemin)
    if not m:
        return
    # La date est celle de la SAUVEGARDE : une copie qui n'avance plus vieillit et déclenche l'alerte.
    ecrire_etat(conf, "copie", {"horodatage": m["horodatage"], "fichier": os.path.basename(chemin),
                                "lignes": sum(m["tables"].values()), "octets": m["octets"]})
    purger(conf, res, base, chemin)


def etat(conf, res, quoi=None):
    """Âge de la dernière sauvegarde (ou copie, ou restauration) réussie. Pour Zabbix."""
    quoi = quoi or "sauvegarde"
    if quoi not in ("sauvegarde", "copie", "restauration"):
        raise ErreurConfig("valeurs possibles : sauvegarde, copie, restauration")
    res.cible = quoi
    try:
        with open(_chemin_etat(conf, quoi), encoding="utf-8") as f:
            d = json.load(f)
        quand = datetime.fromisoformat(d["horodatage"])
        age = (datetime.now().astimezone() - quand).total_seconds() / 60
    except FileNotFoundError:
        res.ajouter(quoi, CRITIQUE, "aucune réussite enregistrée")
        return
    except (OSError, ValueError, KeyError, TypeError) as e:
        res.ajouter(quoi, INCONNU, f"état illisible ({type(e).__name__})")
        return
    if age < -5:
        res.ajouter(quoi, INCONNU, "date dans le futur : horloge à vérifier")
        return
    a, c = conf["sauvegarde"]["alerte_min"] if quoi != "restauration" else [
        j * 1440 for j in conf["sauvegarde"]["alerte_restauration_j"]]
    code = CRITIQUE if age >= c else AVERTISSEMENT if age >= a else OK
    res.donnees.update(d)
    if d.get("alerte"):
        res.ajouter("contenu", AVERTISSEMENT, str(d["alerte"]))
    res.ajouter(quoi, code, f"dernière réussite il y a {age:.0f} min ({quand:%d/%m/%Y %H:%M})", round(age))


def restauration(conf, res, fichier=None):
    """Restaure la dernière sauvegarde dans un MySQL jetable et compare le nombre de lignes par table."""
    base = conf["mysql"]["base"]
    if not fichier:
        toutes = lister(conf["sorties"]["sauvegardes"], base)
        if not toutes:
            res.ajouter("sauvegarde", CRITIQUE, "aucune sauvegarde à restaurer")
            return
        fichier = toutes[0][1]
    res.cible = os.path.basename(fichier)
    if not shutil.which("docker"):
        raise ErreurConfig("docker introuvable : le test de restauration en a besoin")
    m = _valide(conf, res, fichier)
    if not m:
        return
    nom = f"ntl-restauration-{os.getpid()}"
    mysql = ["docker", "exec", "-i", nom, "mysql", "-h127.0.0.1", "--default-character-set=utf8mb4"]

    def lancer(commande, **o):
        return subprocess.run(commande, capture_output=True, timeout=900, **o)

    # Sans réseau : ce MySQL ne peut joindre personne, et personne ne peut le joindre.
    p = lancer(["docker", "run", "-d", "--rm", "--name", nom, "--network", "none", "--memory", "1g",
                "-e", "MYSQL_ALLOW_EMPTY_PASSWORD=1", "-e", "MYSQL_DATABASE=ntl_test", conf["sauvegarde"]["image"]])
    if p.returncode:
        raise RuntimeError("docker : " + p.stderr.decode("utf-8", "replace").strip()[-160:])
    try:
        for _ in range(90):
            if lancer(mysql + ["-e", "SELECT 1", "ntl_test"]).returncode == 0:
                break
            time.sleep(2)
        else:
            raise RuntimeError("le MySQL de test ne démarre pas")
        t = time.monotonic()
        with open(fichier, "rb") as f:
            p = lancer(mysql + ["ntl_test"], stdin=f)
        duree = round(time.monotonic() - t, 1)
        if p.returncode:
            res.ajouter("restauration", CRITIQUE, p.stderr.decode("utf-8", "replace").strip()[-160:])
            return
        ecarts = []
        for table, attendu in m["tables"].items():
            p = lancer(mysql + ["-N", "ntl_test"], input=f"SELECT COUNT(*) FROM {sauvegarde._id(table)}".encode())
            lu = p.stdout.decode().strip()
            if lu != str(attendu):
                ecarts.append(f"{table} : {lu or 'absente'} au lieu de {attendu}")
        if ecarts:
            res.ajouter("comparaison", CRITIQUE, " ; ".join(ecarts))
            return
        res.donnees.update(duree_restauration_s=duree, tables=m["tables"])
        res.ajouter("restauration", OK, f"{len(m['tables'])} tables, {sum(m['tables'].values())} lignes en {duree} s", duree)
        ecrire_etat(conf, "restauration", {"horodatage": datetime.now().astimezone().isoformat(timespec="seconds"),
                                           "fichier": os.path.basename(fichier), "duree_s": duree})
    finally:
        lancer(["docker", "rm", "-f", nom])
