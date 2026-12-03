# OpenTofu : depuis la 1.10, l'image officielle ne s'utilise plus directement,
# on copie son binaire (méthode recommandée par opentofu.org).
FROM ghcr.io/opentofu/opentofu:1-minimal AS tofu

FROM python:3.12-slim
COPY --from=tofu /usr/local/bin/tofu /usr/local/bin/tofu

# Réseau de l'école : apt en HTTP arrive corrompu, on passe les dépôts en HTTPS.
RUN sed -i 's|http://|https://|g' /etc/apt/sources.list.d/debian.sources \
 && apt-get update \
 && apt-get install -y --no-install-recommends openssh-client sshpass git nano \
 && rm -rf /var/lib/apt/lists/*

# Paquet "ansible" 11 = ansible-core 2.18 + collections (community.mysql,
# community.docker, ansible.windows, microsoft.ad...). Version figée pour le groupe.
RUN pip install --no-cache-dir "ansible~=11.0" pywinrm

ENV EDITOR=nano \
    ANSIBLE_FORCE_COLOR=1
WORKDIR /work/ansible
