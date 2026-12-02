"""Liste des fonctions de l'outil : le menu et la ligne de commande en sont déduits.

Ajouter une fonction = ajouter une entrée ici, rien d'autre à modifier.
"""

from collections import namedtuple

from . import audit, diagnostic, planification, sauvegarde


class Argument(namedtuple("Argument", "nom question defaut", defaults=(None,))):
    @property
    def cle(self):
        return self.nom.replace("-", "_")


Fonction = namedtuple("Fonction", "module titre_module action titre appel arguments secrets", defaults=((), ()))


def _liste(section, cle):
    return lambda conf: ",".join(conf[section][cle])


def _valeur(section, cle):
    return lambda conf: str(conf[section][cle])


DIAG, SAUV, AUD = "Diagnostic", "Sauvegarde WMS", "Audit d'obsolescence"
_dc = Argument("controleurs", "Contrôleurs de domaine (séparés par des virgules)", _liste("ad", "controleurs"))
_base = Argument("base", "Base de données", _valeur("mysql", "base"))

FONCTIONS = [
    Fonction("diag", DIAG, "ad", "AD et DNS des contrôleurs de domaine", diagnostic.ad_dns,
             (_dc, Argument("nom-dns", "Nom DNS à résoudre", _valeur("ad", "nom_dns_test"))), ("winrm",)),
    Fonction("diag", DIAG, "mysql", "Base de données MySQL", diagnostic.mysql, (_base,), ("mysql",)),
    Fonction("diag", DIAG, "windows", "Fiche d'un serveur Windows", diagnostic.windows,
             (Argument("hote", "Serveur Windows", lambda c: (c["ad"]["controleurs"] or [""])[0]),), ("winrm",)),
    Fonction("diag", DIAG, "linux", "Fiche d'un serveur Ubuntu / Linux", diagnostic.linux,
             (Argument("hote", "Serveur Linux", lambda c: (c["ssh"]["serveurs"] or [""])[0]),)),
    Fonction("sauvegarde", SAUV, "sql", "Sauvegarder la base au format SQL", sauvegarde.sql, (_base,), ("mysql",)),
    Fonction("sauvegarde", SAUV, "csv", "Exporter une table au format CSV", sauvegarde.csv_table,
             (_base, Argument("table", "Table à exporter")), ("mysql",)),
    Fonction("sauvegarde", SAUV, "verifier", "Vérifier l'intégrité d'une sauvegarde SQL", sauvegarde.verifier,
             (Argument("fichier", "Fichier .sql"),)),
    Fonction("sauvegarde", SAUV, "auto", "Cycle complet : sauvegarde, vérification, rétention", planification.auto, (_base,), ("mysql",)),
    Fonction("sauvegarde", SAUV, "controle", "Contrôler la copie la plus récente et appliquer la rétention", planification.controle, (_base,)),
    Fonction("sauvegarde", SAUV, "etat", "Âge de la dernière réussite (supervision)", planification.etat,
             (Argument("quoi", "sauvegarde, copie ou restauration", lambda c: "sauvegarde"),)),
    Fonction("sauvegarde", SAUV, "restauration", "Tester la restauration dans un MySQL jetable", planification.restauration,
             (Argument("fichier", "Fichier .sql (Entrée : le plus récent)"),)),
    Fonction("audit", AUD, "scan", "Lister les composants d'une plage réseau", audit.scan,
             (Argument("cibles", "Plage (192.168.10.0/24) ou IP séparées par des virgules", _liste("audit", "cibles")),)),
    Fonction("audit", AUD, "os", "Versions et dates de fin de vie d'un OS", audit.versions_os,
             (Argument("os", "OS (ubuntu, windows-server, esxi...)"),)),
    Fonction("audit", AUD, "csv", "Fins de vie d'une liste de composants (CSV)", audit.depuis_csv,
             (Argument("fichier", "Fichier CSV (nom, ip, os, version)"),)),
]
