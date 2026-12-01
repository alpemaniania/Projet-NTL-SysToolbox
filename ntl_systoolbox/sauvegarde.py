"""Module Sauvegarde WMS : dump SQL, export CSV et vérification d'intégrité.

Le dump est écrit en Python : aucun client MySQL à installer, même code sous Windows et Linux.
"""

import csv
import hashlib
import json
import os
import re

from .config import ErreurConfig
from .diagnostic import connexion_mysql
from .resultat import AVERTISSEMENT, CRITIQUE, OK

FIN = "-- Fin de sauvegarde NTL-SysToolbox"
NUMERIQUES = {"tinyint", "smallint", "mediumint", "int", "bigint", "decimal", "float", "double", "year"}
LOT = 500


def _id(nom):
    """Identifiant SQL protégé."""
    return "`" + nom.replace("`", "``") + "`"


def valeur_sql(v, genre):
    """Valeur Python -> texte SQL, sans perte."""
    if v is None:
        return "NULL"
    if isinstance(v, (bytes, bytearray)):
        return "0x" + v.hex() if v else "''"
    texte = str(v)
    if genre in NUMERIQUES and re.fullmatch(r"-?\d+(\.\d+)?([eE][-+]?\d+)?", texte):
        return texte
    for a, b in (("\\", "\\\\"), ("'", "\\'"), ("\0", "\\0"), ("\n", "\\n"), ("\r", "\\r"), ("\x1a", "\\Z")):
        texte = texte.replace(a, b)
    return "'" + texte + "'"


def _connexion(conf, base):
    import pymysql
    from pymysql.converters import conversions
    # Pas de conversion à la lecture : les valeurs restent telles que MySQL les envoie.
    sans = {k: v for k, v in conversions.items() if not isinstance(k, int)}
    cx = connexion_mysql(conf, base, conv=sans, cursorclass=pymysql.cursors.SSCursor, autocommit=True)
    with cx.cursor() as c:
        # 'Z' : les TIMESTAMP sont enregistrés en UTC ; mode SQL vidé pour relire toutes les dates.
        c.execute("SET SESSION time_zone = '+00:00', SESSION sql_mode = ''")
    return cx


def _lignes(cx, sql, args=None):
    with cx.cursor() as c:
        c.execute(sql, args)
        return list(c.fetchall())


def _nom_fichier(res, base, suffixe):
    propre = re.sub(r"[^A-Za-z0-9_-]", "_", base)
    return f"{propre}_{res.debut:%Y-%m-%d_%H%M%S}{suffixe}"


def _ouvrir(chemin, **options):
    """Crée un fichier neuf, lisible par le seul propriétaire sous Linux."""
    return os.fdopen(os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8", **options)


def empreinte(chemin):
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def sql(conf, res, base=None):
    """Sauvegarde complète et cohérente de la base (tables, vues, déclencheurs)."""
    base = base or conf["mysql"]["base"]
    res.cible = f"{conf['mysql']['hote']}/{base}"
    dossier = conf["sorties"]["sauvegardes"]
    os.makedirs(dossier, exist_ok=True)
    final = os.path.join(dossier, _nom_fichier(res, base, ".sql"))
    temp = final + ".part"
    import pymysql
    try:
        cx = _connexion(conf, base)
        with cx, _ouvrir(temp, newline="\n") as f:
            comptes = _ecrire_dump(cx, f, base, res)
        os.replace(temp, final)
    except (pymysql.err.MySQLError, OSError) as e:
        # Pas de sauvegarde : c'est critique, pas seulement inconnu.
        res.ajouter("sauvegarde", CRITIQUE, f"échec : {str(e.args[-1] if e.args else e)[:160]}")
        return
    finally:
        if os.path.exists(temp):
            os.remove(temp)  # jamais de sauvegarde incomplète dans le dossier
    h = empreinte(final)
    with _ouvrir(final + ".sha256", newline="\n") as f:
        f.write(f"{h}  {os.path.basename(final)}\n")
    with _ouvrir(final + ".json", newline="\n") as f:
        json.dump({"base": base, "serveur": conf["mysql"]["hote"], "horodatage": res.debut.isoformat(timespec="seconds"),
                   "sha256": h, "octets": os.path.getsize(final), "tables": comptes}, f, ensure_ascii=False, indent=2)
    res.fichiers += [final, final + ".sha256", final + ".json"]
    res.donnees.update(tables=comptes, sha256=h, octets=os.path.getsize(final))
    res.ajouter("sauvegarde", OK if comptes else CRITIQUE,
                f"{len(comptes)} tables, {sum(comptes.values())} lignes, {os.path.getsize(final)} octets")
    res.ajouter("empreinte SHA-256", OK, h)


def _ecrire_dump(cx, f, base, res):
    with cx.cursor() as c:
        c.execute("SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        c.execute("START TRANSACTION /*!40100 WITH CONSISTENT SNAPSHOT */")
    objets = _lignes(cx, "SELECT TABLE_NAME, TABLE_TYPE, ENGINE FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME", (base,))
    f.write(f"-- NTL-SysToolbox : sauvegarde de {base}\n-- {res.debut.isoformat(timespec='seconds')}\n"
            "SET NAMES utf8mb4;\nSET @ANCIEN_FK = @@FOREIGN_KEY_CHECKS, FOREIGN_KEY_CHECKS = 0;\n"
            "SET @ANCIEN_MODE = @@SQL_MODE, SQL_MODE = 'NO_AUTO_VALUE_ON_ZERO';\n"
            "SET @ANCIEN_TZ = @@TIME_ZONE, TIME_ZONE = '+00:00';\n")
    comptes = {}
    for nom, genre, moteur in objets:
        if genre != "BASE TABLE":
            continue
        if moteur != "InnoDB":
            res.ajouter(f"table {nom}", AVERTISSEMENT, f"moteur {moteur} : cohérence non garantie")
        create = _lignes(cx, f"SHOW CREATE TABLE {_id(nom)}")[0][1]
        f.write(f"\n-- Table {nom}\nDROP TABLE IF EXISTS {_id(nom)};\n{create};\n")
        comptes[nom] = _ecrire_lignes(cx, f, base, nom)
    for nom, genre, _ in objets:
        if genre == "VIEW":
            create = _lignes(cx, f"SHOW CREATE VIEW {_id(nom)}")[0][1]
            create = re.sub(r"\sDEFINER=`(?:[^`]|``)*`@`(?:[^`]|``)*`", "", create, count=1)
            f.write(f"\n-- Vue {nom}\nDROP VIEW IF EXISTS {_id(nom)};\n{create};\n")
    for (nom,) in _lignes(cx, "SELECT TRIGGER_NAME FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=%s ORDER BY ACTION_ORDER", (base,)):
        create = _lignes(cx, f"SHOW CREATE TRIGGER {_id(nom)}")[0][2]
        create = re.sub(r"\sDEFINER=`(?:[^`]|``)*`@`(?:[^`]|``)*`", "", create, count=1)
        f.write(f"\n-- Declencheur {nom}\nDELIMITER $$\n{create}$$\nDELIMITER ;\n")
    autres = _lignes(cx, "SELECT (SELECT COUNT(*) FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=%s) + (SELECT COUNT(*) FROM information_schema.EVENTS WHERE EVENT_SCHEMA=%s)", (base, base))
    if int(autres[0][0]):
        res.ajouter("routines et événements", AVERTISSEMENT, f"{autres[0][0]} objet(s) non sauvegardé(s)")
    f.write("\nSET TIME_ZONE = @ANCIEN_TZ;\nSET SQL_MODE = @ANCIEN_MODE;\nSET FOREIGN_KEY_CHECKS = @ANCIEN_FK;\n" + FIN + "\n")
    return comptes


def _ecrire_lignes(cx, f, base, table):
    cols = [(n, t) for n, t, extra in _lignes(
        cx, "SELECT COLUMN_NAME, DATA_TYPE, EXTRA FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s ORDER BY ORDINAL_POSITION", (base, table))
        if "VIRTUAL GENERATED" not in extra and "STORED GENERATED" not in extra]  # recalculées par MySQL
    liste = ", ".join(_id(n) for n, _ in cols)
    total = 0
    with cx.cursor() as c:
        c.execute(f"SELECT {liste} FROM {_id(table)}")
        while lot := c.fetchmany(LOT):
            f.write(f"INSERT INTO {_id(table)} ({liste}) VALUES\n" + ",\n".join(
                "(" + ", ".join(valeur_sql(v, t) for v, (_, t) in zip(ligne, cols)) + ")" for ligne in lot) + ";\n")
            total += len(lot)
    return total


def csv_table(conf, res, base=None, table=None):
    """Export d'une table au format CSV (UTF-8, séparateur ;)."""
    base = base or conf["mysql"]["base"]
    if not table:
        raise ErreurConfig("nom de table obligatoire")
    res.cible = f"{base}.{table}"
    cx = _connexion(conf, base)
    with cx:
        connues = [r[0] for r in _lignes(cx, "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s", (base,))]
        if table not in connues:  # liste blanche : aucun nom saisi n'entre tel quel dans une requête
            raise ErreurConfig(f"table inconnue : {table} (connues : {', '.join(sorted(connues))})")
        dossier = conf["sorties"]["sauvegardes"]
        os.makedirs(dossier, exist_ok=True)
        final = os.path.join(dossier, _nom_fichier(res, f"{base}_{table}", ".csv"))
        temp, total = final + ".part", 0
        try:
            with _ouvrir(temp, newline="") as f, cx.cursor() as c:
                c.execute(f"SELECT * FROM {_id(table)}")
                w = csv.writer(f, delimiter=";")
                w.writerow([d[0] for d in c.description])
                while lot := c.fetchmany(LOT):
                    w.writerows([["" if v is None else v.hex() if isinstance(v, bytes) else v for v in l] for l in lot])
                    total += len(lot)
            os.replace(temp, final)
        finally:
            if os.path.exists(temp):
                os.remove(temp)
    h = empreinte(final)
    res.fichiers.append(final)
    res.donnees.update(lignes=total, sha256=h)
    res.ajouter("export CSV", OK, f"{total} lignes")
    res.ajouter("empreinte SHA-256", OK, h)


def verifier(conf, res, fichier=None):
    """Compare une sauvegarde à son empreinte et contrôle qu'elle est complète."""
    if not fichier:
        raise ErreurConfig("fichier obligatoire")
    res.cible = fichier
    if not os.path.isfile(fichier):
        res.ajouter("fichier", CRITIQUE, "introuvable")
        return
    try:
        with open(fichier + ".sha256", encoding="utf-8") as f:
            attendue = f.read().split()[0]
        ok = attendue == empreinte(fichier)
        res.ajouter("empreinte", OK if ok else CRITIQUE, "conforme" if ok else "DIFFÉRENTE : fichier modifié ou abîmé")
    except (OSError, IndexError):
        res.ajouter("empreinte", AVERTISSEMENT, "fichier .sha256 absent ou vide")
    with open(fichier, "rb") as f:
        f.seek(max(0, os.path.getsize(fichier) - 200))
        complet = f.read().rstrip().endswith(FIN.encode())
    res.ajouter("fin de fichier", OK if complet else CRITIQUE, "complète" if complet else "sauvegarde incomplète")
