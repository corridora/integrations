FROM composer:2.8.12 AS composer
FROM wordpress:6.9-php8.3-apache

RUN apt-get update \
    && apt-get install -y --no-install-recommends $PHPIZE_DEPS unzip \
    && pecl install opentelemetry-1.5.0 \
    && docker-php-ext-enable opentelemetry \
    && rm -rf /var/lib/apt/lists/* /tmp/pear

COPY --from=composer /usr/bin/composer /usr/local/bin/composer
WORKDIR /opt/otel-wordpress
COPY composer.json composer.lock ./
RUN composer install --no-dev --no-interaction --prefer-dist --optimize-autoloader \
    && composer check-platform-reqs --no-dev
COPY otel.ini /usr/local/etc/php/conf.d/99-otel-wordpress.ini
COPY setup.php /opt/otel-wordpress/setup.php
WORKDIR /var/www/html
