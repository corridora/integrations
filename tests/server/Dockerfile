FROM node:26.13.1-bookworm-slim AS node
FROM wordpress:6.9-php8.3-apache AS wordpress
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-venv python3-pip ca-certificates curl openssl procps passwd \
    apache2 libapache2-mod-php8.3 php8.3-cli php8.3-dev php8.3-fpm php8.3-curl \
    php8.3-mysql php8.3-xml php8.3-mbstring php-pear composer \
    mariadb-server build-essential autoconf systemd \
    && rm -rf /var/lib/apt/lists/*
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && useradd --create-home app && mkdir -p /srv/node /srv/python /var/www/wordpress /run/php /fixtures
COPY --from=wordpress /usr/src/wordpress/ /var/www/wordpress/
RUN cd /srv/node && npm init -y && npm install --ignore-scripts express@5.2.1 pino@9.9.0 winston@3.19.0 \
    && python3 -m venv /srv/python/.venv \
    && /srv/python/.venv/bin/pip install fastapi==0.141.1 uvicorn==0.54.0 \
    && chown -R app:app /srv/node /srv/python
COPY lib/ /repo/lib/
COPY node-express/agent/ /repo/node-express/agent/
COPY python-fastapi/agent/ /repo/python-fastapi/agent/
COPY wordpress-php-apache/agent/ /repo/wordpress-php-apache/agent/
COPY node-express/setup.sh /repo/node-express/setup.sh
COPY python-fastapi/setup.sh /repo/python-fastapi/setup.sh
COPY wordpress-php-apache/setup.sh /repo/wordpress-php-apache/setup.sh
COPY tests/server/systemctl.py /usr/bin/systemctl
COPY tests/server/run.py /fixtures/run.py
RUN chmod 755 /usr/bin/systemctl
CMD ["python3", "/fixtures/run.py"]
