# NTL-SysToolbox (MSPR E6.1)

Outil en ligne de commande pour NordTransit Logistics, sous Windows et Linux :
diagnostic des services, sauvegarde de la base WMS, audit d'obsolescence.

```bash
pip install .
ntl            # menu interactif
ntl --help     # ligne de commande
```

Explication du code, installation et commandes : [docs/CODE.md](docs/CODE.md).

---

## Infrastructure : ntl-lab — labo de test de NTL-SysToolbox (MSPR E6.1)

Configuration du labo en code : Ansible et OpenTofu tournent dans un conteneur
sur CTRL-01, et configurent DC01 (Windows Server), WMS-DB (Ubuntu, MySQL 8.4 en conteneur)
et SUPER-01 (Zabbix 7.0 LTS en conteneurs).

Le guide pas à pas complet est dans le doc « Labo NTL-SysToolbox — guide d'installation pas à pas ».

## Démarrage rapide (sur CTRL-01)

```bash
docker compose build
alias nt='docker compose -f ~/ntl-lab/compose.yaml run --rm toolbox'

openssl rand -hex 16 > .vault_pass && chmod 600 .vault_pass
cp ansible/vault.yml.example ansible/group_vars/all/vault.yml   # puis remplir
nt ansible-vault encrypt group_vars/all/vault.yml

# corriger les IP dans ansible/inventory.ini, puis :
nt ansible linux -m ping
nt ansible-playbook docker.yml wms-db.yml super-01.yml
nt ansible-playbook labo-ips.yml        # après l'installation des agents Zabbix
# agents Zabbix déjà réglés sur une autre adresse : --skip-tags agents
```

## Une IP a changé ?

1. Corriger `ansible/inventory.ini` (seule source de vérité des IP).
2. `nt ansible-playbook labo-ips.yml` : DNS de DC01, agents Zabbix et adresses de l'outil
   (étiquettes `dns`, `agents`, `outil` ; `--skip-tags agents` pour ne pas toucher aux agents).

## Vérifier avant chaque commit

```bash
head -1 ansible/group_vars/all/vault.yml   # doit afficher $ANSIBLE_VAULT
```

## Jamais dans Git

`.vault_pass`, les fichiers `.env`, et `group_vars/all/vault.yml` non chiffré.
