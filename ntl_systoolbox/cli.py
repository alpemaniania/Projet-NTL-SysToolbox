"""Ligne de commande. Sans argument : menu interactif. Avec : mode supervision."""

import argparse
import sys

from . import __version__
from .config import ErreurConfig, charger
from .registre import FONCTIONS
from .resultat import INCONNU, Resultat


def analyseur():
    p = argparse.ArgumentParser(prog="ntl", description="NTL-SysToolbox (sans argument : menu interactif)")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--config", help="fichier TOML (défaut : config.toml ou NTL_CONFIG)")
    modules = p.add_subparsers(dest="module", metavar="MODULE")
    groupes = {}
    for f in FONCTIONS:
        if f.module not in groupes:
            sous = modules.add_parser(f.module, help=f.titre_module)
            groupes[f.module] = sous.add_subparsers(dest="action", metavar="ACTION", required=True)
        a = groupes[f.module].add_parser(f.action, help=f.titre)
        a.add_argument("--quiet", action="store_true", help="n'affiche rien (code retour seulement)")
        a.add_argument("--json", action="store_true", help="affiche le JSON au lieu du texte")
        a.set_defaults(fonction=f)
        for arg in f.arguments:
            a.add_argument("--" + arg.nom, help=arg.question, default=None)
    return p


def executer(fonction, conf, valeurs, quiet=False, en_json=False):
    """Lance une fonction, affiche le résultat, écrit le JSON, renvoie le code retour."""
    import json
    res = Resultat(f"{fonction.module} {fonction.action}")
    try:
        fonction.appel(conf, res, **valeurs)
    except ErreurConfig as e:
        res.ajouter("configuration", INCONNU, str(e))
    except Exception as e:  # une panne de l'outil ne doit jamais ressembler à un succès
        res.ajouter("exécution", INCONNU, f"{type(e).__name__} : {e}")
    try:
        chemin = res.enregistrer(conf["sorties"]["dossier"])
    except OSError as e:
        chemin = None
        res.ajouter("journal JSON", INCONNU, f"non écrit : {e}")
    if not quiet:
        if en_json:
            print(json.dumps(res.en_dict(), ensure_ascii=False, indent=2, default=str))
        else:
            print(res.texte())
            if chemin:
                print(f"  json : {chemin}")
    return res.code


def main(argv=None):
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")  # accents sous Windows
    # argparse sort avec le code 2 en cas d'erreur de syntaxe : ici 2 veut dire CRITIQUE.
    try:
        args = analyseur().parse_args(argv)
    except SystemExit as e:
        return 0 if e.code in (0, None) else INCONNU
    try:
        conf = charger(args.config)
    except ErreurConfig as e:
        print(f"Erreur de configuration : {e}", file=sys.stderr)
        return INCONNU
    if not args.module:
        from .menu import menu
        return menu(conf)
    f = args.fonction
    valeurs = {a.cle: getattr(args, a.cle) for a in f.arguments}
    return executer(f, conf, valeurs, args.quiet, args.json)
