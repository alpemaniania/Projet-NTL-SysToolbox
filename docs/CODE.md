# NTL-SysToolbox : le code expliqué

## 1. Où va chaque fichier et à quoi il sert

```
Projet-NTL-SysToolbox/
├── ntl_systoolbox/        le code de l'outil
│   ├── __init__.py        numéro de version
│   ├── __main__.py        permet « python -m ntl_systoolbox »
│   ├── cli.py             ligne de commande, exécution, code retour
│   ├── menu.py            menu interactif
│   ├── registre.py        liste des fonctions et de leurs arguments
│   ├── config.py          fichier TOML + variables d'environnement + secrets
│   ├── resultat.py        texte, JSON horodaté, codes 0 à 3
│   ├── diagnostic.py      module 1 : AD/DNS, MySQL, Windows, Linux
│   ├── sauvegarde.py      module 2 : SQL, CSV, vérification
│   ├── planification.py   sauvegarde automatique : cycle, rétention, état, restauration
│   └── audit.py           module 3 : scan, fins de vie, rapport
├── tests/                 tests automatiques, sans réseau
├── exemples/              inventaire CSV tiré des annexes du sujet
├── zabbix/                script et réglage pour la supervision
├── config.example.toml    configuration à copier en config.toml
├── requirements.txt       bibliothèques Python
├── pyproject.toml         rend la commande « ntl » installable
└── ansible/, docker/, windows/, compose.yaml    infrastructure du labo
```

| Machine | Emplacement | Pourquoi |
|---|---|---|
| super-01 | `/opt/ntl-systoolbox` | machine qui exécute l'outil et la supervision |
| super-01 | `/etc/ntl-systoolbox/labo.env` | adresses, écrites par `labo-ips.yml` |
| super-01 | `/etc/ntl-systoolbox/secrets.env` | mots de passe, `root:zabbix`, droits 640 |
| super-01 | `/usr/local/bin/ntl-check` | appelé par l'agent Zabbix |
| wms-db | compte `ntl-diag` | lecture par SSH, sans sudo |
| DC01 | compte `svc-ntltoolbox` | lecture par WinRM, voir `windows/` |
| PC Windows | dossier au choix | même code, pour la démonstration |

## 2. Installation

Windows (PowerShell), Python 3.11 ou plus :

```powershell
git clone https://github.com/alpemaniania/Projet-NTL-SysToolbox.git
cd Projet-NTL-SysToolbox
py -m venv .venv
.venv\Scripts\pip install .
copy config.example.toml config.toml
.venv\Scripts\ntl
```

super-01 (Linux) :

```bash
sudo git clone https://github.com/alpemaniania/Projet-NTL-SysToolbox.git /opt/ntl-systoolbox
cd /opt/ntl-systoolbox
sudo python3 -m venv .venv
sudo .venv/bin/pip install .
```

Après un `git pull`, relancer `pip install .`. Pour le scan : installer `nmap`.

## 3. Le chemin d'une commande

`ntl diag mysql` :

1. `cli.py` lit les arguments, `config.py` charge la configuration.
2. `registre.py` dit quelle fonction appeler : `diagnostic.mysql`.
3. La fonction ajoute ses contrôles dans un `Resultat`.
4. `cli.py` affiche le texte, écrit le JSON et renvoie le code retour.

Le menu fait la même chose, après avoir demandé les arguments. **Ajouter une fonction** : écrire la fonction, puis une entrée dans `registre.py` ; le menu et la ligne de commande suivent.

## 4. Le socle

**`resultat.py`** : chaque contrôle a un code. Le code final est le plus grave, dans l'ordre OK, avertissement, inconnu, critique. Sans aucun contrôle, le résultat est « inconnu » : ne rien vérifier n'est pas un succès. Le JSON n'écrase jamais un autre JSON.

| Code | Sens |
|---|---|
| 0 | OK |
| 1 | avertissement |
| 2 | critique |
| 3 | inconnu : contrôle impossible ou mal configuré |

**`config.py`** : valeurs par défaut, puis fichier, puis environnement. Une clé inconnue est refusée, pour repérer les fautes de frappe. Les mots de passe ne sont lus que dans `NTL_MYSQL_PASSWORD` et `NTL_WINRM_PASSWORD`, ou saisis au menu sans être affichés.

**`cli.py`** : une erreur imprévue donne le code 3, jamais 0. Une faute de syntaxe donne 3 et non 2, qui signifierait « critique ».

## 5. Module Diagnostic

| Fonction | Comment |
|---|---|
| AD et DNS | LDAP anonyme (domaine, synchronisation), résolution A et SRV auprès de chaque contrôleur, puis NTDS, DNS, Netlogon et Kdc par WinRM |
| MySQL | connexion chiffrée, version, uptime, connexions, tables, lecture |
| Windows | une requête PowerShell en PSRP : OS, uptime, CPU, RAM, disques |
| Linux | une commande SSH en lecture : `/etc/os-release`, `/proc`, `df` |

- **`pypsrp` et non `pywinrm`** : le second est refusé à un compte non administrateur.
- **CPU Linux** : deux mesures de `/proc/stat` à une seconde d'écart.
- **SSH** : un serveur absent de `known_hosts` est refusé.
- **Sans compte WinRM**, les services ne sont pas vérifiés ; le JSON le signale dans `non_verifie`.
- **MySQL sans `ca`** : la connexion est chiffrée mais l'identité du serveur n'est pas vérifiée.

## 6. Module Sauvegarde

- **Cohérence** : transaction `REPEATABLE READ` avec instantané ; toutes les tables InnoDB sont lues au même instant.
- **Sans perte** : les valeurs restent telles que MySQL les envoie ; les binaires sont en hexadécimal et les dates en UTC.
- **Intégrité** : écriture dans un fichier `.part`, renommé à la fin ; empreinte SHA-256 et ligne de fin vérifiables.
- **Traçabilité** : nombre de lignes par table, empreinte et date dans le JSON.
- **Échec** : code critique, et aucun fichier incomplet.
- **CSV** : le nom de la table est comparé à la liste des tables, ce qui empêche une injection SQL.
- **Limites** : procédures et événements non sauvegardés (avertissement s'ils sont visibles).

**Sauvegarde automatique** (`planification.py`, déployée par `ansible/sauvegarde.yml`) : toutes les heures sur super-01, copie tirée par ctrl-01, test de restauration chaque dimanche, rétention 48 h / 7 jours / 4 semaines / 6 mois, alerte si le contenu chute. Commandes : `ntl sauvegarde auto | controle | etat | restauration`. Détails dans le document « Sauvegarde WMS ».

Restaurer, dans une base de test : `mysql -h <hôte> -u <admin> -p wms_test < wms_<date>.sql`

## 7. Module Audit

1. **scan** : vérifie que la cible est une IP ou une plage (1024 adresses au plus), lance nmap, déduit l'OS. La bannière SSH prime sur l'empreinte réseau, moins fiable ; chaque résultat a un niveau de confiance. Sans droits administrateur, l'OS vient des services seulement.
2. **os** : toutes les versions d'un OS et leurs fins de vie, depuis endoflife.date.
3. **csv** : lit `nom;ip;os;version`, calcule le statut, écrit un rapport HTML et CSV.

| Statut | Règle |
|---|---|
| Non supporté | date de fin dépassée |
| Bientôt non supporté | fin dans 180 jours ou moins (réglable) |
| Supporté | date plus lointaine |
| Inconnu | version absente, ou éditions aux statuts différents |

Une version n'est jamais devinée : « Windows 10 » seul reste inconnu, car les éditions LTSC ont d'autres dates. Hors ligne, la dernière copie est utilisée et sa date affichée.

## 8. Commandes

```bash
ntl                                          # menu interactif
ntl diag ad
ntl diag mysql
ntl diag windows --hote 192.168.10.1
ntl diag linux --hote 192.168.10.21
ntl sauvegarde sql
ntl sauvegarde csv --table expeditions
ntl sauvegarde verifier --fichier sauvegardes/wms_<date>.sql
ntl audit scan --cibles 192.168.10.1,192.168.10.21
ntl audit os --os "Windows Server"
ntl audit csv --fichier exemples/inventaire-annexes.csv
```

`--quiet` n'affiche rien, `--json` affiche le JSON. `--config` se place avant le module. Fichiers produits : `sorties/`, `sauvegardes/`, `rapports/`.

## 9. Zabbix

1. Copier `zabbix/ntl-check` dans `/usr/local/bin` (droits 755) et `zabbix/ntl-systoolbox.conf` dans `/etc/zabbix/zabbix_agent2.d/`.
2. `sudo install -d -o zabbix -g zabbix -m 750 /var/lib/ntl-systoolbox`
3. `sudo systemctl restart zabbix-agent2`, puis `sudo -u zabbix ntl-check ad` : 0 attendu.

Chaque contrôle écrit un JSON : prévoir un nettoyage, par exemple `find /var/lib/ntl-systoolbox -name '*.json' -mtime +30 -delete` chaque nuit.

## 10. Tests

`python -m unittest` : 28 tests sans réseau, réussis sous Windows et Linux. Vérifié aussi sur de vraies machines : les quatre diagnostics, une sauvegarde restaurée avec des sommes de contrôle identiques, les pannes (DNS arrêté, mauvais mot de passe, hôte absent) et le scan.
