# WordPress + Apache

Automatically trace WordPress requests and database calls through Apache and PHP, then export them over OTLP/HTTP protobuf. The included Docker Compose lab sends real requests through WordPress, an OpenTelemetry Collector, and Jaeger. No WordPress core edits or WordPress plugin are required.

Start with [shared connection settings](https://www.corridora.com/docs/collect/setup/common), the [PHP language guide](https://www.corridora.com/docs/collect/setup/backend/languages/php), and the [ingest reference](https://www.corridora.com/docs/reference/ingest). This recipe enables **backend traces**. Apache logs, server metrics, and browser RUM are separate integrations.

## Set up monitoring

The canonical source is [corridora/integrations/wordpress-php-apache](https://github.com/corridora/integrations/tree/main/wordpress-php-apache). Clone the repository, or download the files listed below into one directory:

```sh
git clone https://github.com/corridora/integrations.git
cd integrations/wordpress-php-apache
bash setup.sh
bash setup.sh --verify
```

Download [setup.sh](https://www.corridora.com/docs-files/public/integrations/wordpress-php-apache/setup.sh) and [env.example](https://www.corridora.com/docs-files/public/integrations/wordpress-php-apache/env.example) when using individual files. The Bash script prepares monitoring dependencies and creates `.env` only if it is missing. It preserves existing configuration and does not execute `.env` as shell code. Use `bash setup.sh --help` for its options.

`bash setup.sh --start` builds and starts the instrumented Docker lab. `--verify` also initializes its disposable database and runs the PHP trace check. Set `WORDPRESS_PORT`, `JAEGER_PORT`, and `OTEL_SERVICE_NAME` in `.env` as needed; the setup script discovers the actual local ports and service for verification. For a manual `php verify.php` invocation with custom ports, supply `--wordpress-url` and `--jaeger-url`. After configuring your Corridora endpoint and key, use `bash setup.sh --start --corridora` to switch the Collector to Corridora. This remote-export mode cannot be combined with local `--verify`.

## Versions and coverage

The recipe pins PHP SDK **1.18.0**, OTLP exporter **1.6.0**, WordPress instrumentation **0.2.0**, Guzzle adapter **1.1.0**, and the PHP OpenTelemetry extension **1.5.0**. The Composer lockfile fixes transitive dependencies for PHP 8.3. The lab uses WordPress's `6.9-php8.3-apache` image, MariaDB `11.4`, Collector Contrib **0.160.0**, and Jaeger **2.23.0**.

Verified on **2026-12-02** with WordPress **6.9.4**, PHP **8.3.31**, Apache **2.4.67**, and a PHP **8.4.14** host verifier. The homepage, REST API, and login requests passed end-to-end trace checks with 35, 12, and 11 spans respectively. Span counts can change with WordPress data and versions; the verifier checks request context and database instrumentation rather than those exact counts. Image tags can receive updates, so repeat the check on your resolved images.

WordPress instrumentation is a pre-1.0 package. Version `0.3.0` failed local acceptance: its `wp_initial_constants` hook referenced an unimported `HttpAttributes` class, preventing the incoming request span from being created. This recipe pins `0.2.0` rather than silently patching installed vendor files. Repeat the acceptance check before upgrading it.

The pinned instrumentation creates an incoming WordPress request span, WordPress lifecycle spans, and `wpdb` database spans. Its lifecycle spans can also have SERVER kind; the verifier identifies the incoming request by its remote parent, not by assuming every SERVER span is an independent request. Do not use these span kinds alone to count requests. Successful HTTP response status is checked at the client; this instrumentation version does not attach a success status to every request span.

## Download the lab

Save these files together in a new directory:

- [setup.sh](https://www.corridora.com/docs-files/public/integrations/wordpress-php-apache/setup.sh) and [env.example](https://www.corridora.com/docs-files/public/integrations/wordpress-php-apache/env.example)
- [Dockerfile](https://www.corridora.com/docs-files/public/integrations/wordpress-php-apache/Dockerfile), [compose.yaml](https://www.corridora.com/docs-files/public/integrations/wordpress-php-apache/compose.yaml), and [otel.ini](https://www.corridora.com/docs-files/public/integrations/wordpress-php-apache/otel.ini)
- [composer.json](https://www.corridora.com/docs-files/public/integrations/wordpress-php-apache/composer.json) and [composer.lock](https://www.corridora.com/docs-files/public/integrations/wordpress-php-apache/composer.lock)
- [collector.yaml](https://www.corridora.com/docs-files/public/integrations/wordpress-php-apache/collector.yaml) and [jaeger.yaml](https://www.corridora.com/docs-files/public/integrations/wordpress-php-apache/jaeger.yaml)
- [setup.php](https://www.corridora.com/docs-files/public/integrations/wordpress-php-apache/setup.php) and [verify.php](https://www.corridora.com/docs-files/public/integrations/wordpress-php-apache/verify.php)
- Optional Corridora export: [compose.corridora.yaml](https://www.corridora.com/docs-files/public/integrations/wordpress-php-apache/compose.corridora.yaml) and [collector-corridora.yaml](https://www.corridora.com/docs-files/public/integrations/wordpress-php-apache/collector-corridora.yaml)

You need Docker Compose v2, a running Docker engine, and PHP 8.3 or later on the host for the verifier. The first build downloads images, compiles the OpenTelemetry extension, and installs the locked Composer packages. The Dockerfile extends the official WordPress image, whose PHP configuration lives under `/usr/local/etc/php`; Debian package paths such as `/etc/php/8.3/apache2` do not apply inside this image.

The lab publishes WordPress on `127.0.0.1:8080` and Jaeger on `127.0.0.1:16686`. MariaDB and the Collector remain on the Compose network. The database passwords in Compose are disposable example values. Use a new lab directory and free those ports before starting; do not connect this setup to an existing WordPress database.

## Run and verify

From the downloaded directory:

```sh
docker compose config --quiet
docker compose up -d --build
docker compose exec -T \
  -e OTEL_SDK_DISABLED=true \
  -e OTEL_PHP_DISABLED_INSTRUMENTATIONS=wordpress \
  wordpress php /opt/otel-wordpress/setup.php
php verify.php
```

The initializer installs a sample WordPress site only in the lab database. It generates a random administrator password without printing it. You can browse the sample homepage at `http://localhost:8080`; administrator login is unnecessary for verification. The SDK and WordPress instrumentation are disabled during initialization so installation SQL is not exported as test traffic.

The verifier sends HTTP GET requests to the homepage, REST API (`/?rest_route=/`), and login page. The REST form works without configuring pretty permalinks. Each request carries a fresh W3C `traceparent`. It polls Jaeger's local API for the exported trace and fails unless it finds:

- An HTTP 200 response from WordPress.
- The same trace ID and remote parent span ID on the incoming request span.
- The expected service name, a positive request span duration, and automatically generated `wpdb.query` spans.
- Delivery through the PHP OTLP exporter, Collector, and Jaeger rather than a manually fabricated test span.

On success it prints JSON with `status: "passed"`, trace IDs, and span counts. Batching can delay visibility by several seconds. To prove that identity failures are detected, run this command; it must exit nonzero with `Service identity mismatch`:

```sh
php verify.php --expect-service=deliberately-wrong
```

Open `http://localhost:16686`, select service **wordpress-example**, and inspect one of the printed trace IDs. Jaeger uses memory storage; restarting it clears the traces. These checks establish local trace delivery. They do not prove Corridora authentication, storage, or visibility.

Check startup and export errors with:

```sh
docker compose ps
docker compose logs --tail=100 wordpress collector jaeger
docker compose exec wordpress php --ri opentelemetry
```

The last command checks the container's CLI extension; the actual HTTP acceptance test establishes that Apache's PHP runtime is instrumented too.

## PHP bootstrap

The Dockerfile installs the extension into the PHP runtime that Apache uses. Composer dependencies live in `/opt/otel-wordpress`, outside the public `/var/www/html` tree. `otel.ini` sets `auto_prepend_file` to their autoloader, so Composer registers the SDK and WordPress hooks before WordPress functions run. Compose supplies `OTEL_PHP_AUTOLOAD_ENABLED=true` and the exporter settings as environment variables.

`http://collector:4318` is a **base URL** reachable from the WordPress container; the PHP HTTP exporter adds `/v1/traces`. Container-local `127.0.0.1` would refer to WordPress itself. The shared exporter timeout is **5 seconds**. Metrics and logs exporters are explicitly disabled, and `always_on` sampling keeps the local acceptance traces observable.

Choose a single SDK initialization path when adapting an existing site. Extend an existing provider or bootstrap instead of installing a second SDK. Preserve any existing `auto_prepend_file` behavior while ensuring Composer loads before WordPress starts. Do not copy the standalone manual provider from the PHP language guide on top of this autoloaded setup.

## Send traces to Corridora

Keep the ingest key on the Collector and leave the WordPress endpoint pointed at `http://collector:4318`. The optional override switches the Collector's trace exporter from Jaeger to Corridora. Load your supplied **HTTPS ingest base URL** and an active **ingest key** into the shell or deployment's secret mechanism:

```sh
export CORRIDORA_OTLP_ENDPOINT='https://YOUR_INGEST_HOST'
export CORRIDORA_INGEST_KEY="$(python3 -c 'import getpass; print(getpass.getpass("Ingest key: "))')"
docker compose -f compose.yaml -f compose.corridora.yaml config --quiet
docker compose -f compose.yaml -f compose.corridora.yaml up -d collector
```

The optional hidden-input prompt uses Python 3; use your existing secret manager instead when available. Do not save keys in the example files. Docker administrators can inspect container environment variables; they are a configuration mechanism rather than a secret isolation boundary. Avoid printing the fully resolved Compose configuration with credentials loaded.

The exporter sends `X-CORRIDORA-KEY`; the endpoint should omit `/v1/traces` because the exporter appends it. This recipe exports traces only. Follow the [Collector guide](https://www.corridora.com/docs/collect/collector) to add other signals deliberately.

Generate fresh traffic:

```sh
curl --fail 'http://localhost:8080/'
curl --fail 'http://localhost:8080/?rest_route=/'
```

Search Corridora for service `wordpress-example` and the current time window, then inspect the request and database spans using [stored-data verification](https://www.corridora.com/docs/collect/setup/verification). The local verifier continues to query Jaeger and is intended for the default local configuration. Restore that configuration with `docker compose up -d collector` before rerunning it.

## Existing Apache sites

Inspect the active web PHP version and SAPI first. `php -v` and `php --ini` report CLI configuration and can differ from the web runtime. On Debian/Ubuntu, `apache2ctl -M` helps distinguish `php_module` from `proxy_fcgi_module`, but check the WordPress virtual host and FPM socket as well. Install a matching PHP OpenTelemetry extension using the [upstream extension instructions](https://opentelemetry.io/docs/zero-code/php/), and install this recipe's locked Composer dependencies outside the document root. Do not run Composer as the web-server user or make its vendor directory web-writable.

For **mod_php**, configure the existing WordPress virtual host, using its actual document-root path:

```apache
<Directory /var/www/wordpress>
    php_value auto_prepend_file /opt/otel-wordpress/vendor/autoload.php
</Directory>
```

Load the following environment settings into the Apache service before it starts, for example through the distribution's protected service environment configuration:

```sh
export OTEL_PHP_AUTOLOAD_ENABLED=true
export OTEL_SERVICE_NAME=wordpress
export OTEL_RESOURCE_ATTRIBUTES='deployment.environment.name=production'
export OTEL_TRACES_EXPORTER=otlp
export OTEL_METRICS_EXPORTER=none
export OTEL_LOGS_EXPORTER=none
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318
export OTEL_EXPORTER_OTLP_TIMEOUT=5
export OTEL_PROPAGATORS=tracecontext,baggage
export OTEL_TRACES_SAMPLER=parentbased_traceidratio
export OTEL_TRACES_SAMPLER_ARG=0.1
```

This assumes a Collector on the same host. Apache process environment applies across its virtual hosts; use separate processes or pools when sites need different service identities. An `export` in an interactive shell followed by `sudo systemctl restart` does not automatically configure the system service's environment.

For **PHP-FPM**, put the prepend setting in the dedicated WordPress pool, and explicitly pass the same OTel settings with FPM `env[...]` directives. FPM clears inherited environment by default; there is no need to disable that protection globally. For example:

```ini
php_admin_value[auto_prepend_file] = /opt/otel-wordpress/vendor/autoload.php
env[OTEL_PHP_AUTOLOAD_ENABLED] = true
env[OTEL_SERVICE_NAME] = wordpress
env[OTEL_RESOURCE_ATTRIBUTES] = deployment.environment.name=production
env[OTEL_TRACES_EXPORTER] = otlp
env[OTEL_METRICS_EXPORTER] = none
env[OTEL_LOGS_EXPORTER] = none
env[OTEL_EXPORTER_OTLP_PROTOCOL] = http/protobuf
env[OTEL_EXPORTER_OTLP_ENDPOINT] = http://127.0.0.1:4318
env[OTEL_EXPORTER_OTLP_TIMEOUT] = 5
env[OTEL_PROPAGATORS] = tracecontext,baggage
env[OTEL_TRACES_SAMPLER] = parentbased_traceidratio
env[OTEL_TRACES_SAMPLER_ARG] = 0.1
```

Use the FPM configuration test for the installed PHP version, then restart that pool's service and reload Apache after `apache2ctl configtest` succeeds. Apache `php_value` directives require mod_php and should not be added to an FPM site's `.htaccess`. The Docker acceptance check covers mod_php; this FPM adaptation needs verification on your actual pool and deployment.

## Limits and diagnostics

- **No request span:** check the web SAPI's extension, prepend configuration, SDK autoload flag, exporter, and PHP error log. Verify the pinned instrumentation version. Requests served entirely by a CDN or page cache never reach PHP and will not create PHP spans.
- **Database details:** `wpdb.query` can include full SQL text. Test with synthetic data and apply appropriate redaction or attribute removal before exporting real WordPress user, session, or commerce data. Query spans are not MariaDB server metrics.
- **Incomplete coverage:** REST, login, and homepage requests are exercised here. Verify plugin hooks, WooCommerce, outbound HTTP, AJAX, WP-Cron, background jobs, and WP-CLI separately. This recipe does not promise to instrument every plugin or HTTP client.
- **Apache logs and metrics:** add Collector `filelog` and `apache` receivers separately. Restrict `mod_status` to trusted local access. A Collector container needs explicit networking and read-only log mounts; its `127.0.0.1` is not the Apache host. An incoming access-log `traceparent` identifies the upstream parent, not the new PHP server span.
- **Host and database metrics:** use the [infrastructure](https://www.corridora.com/docs/collect/setup/backend/infrastructure) and [service](https://www.corridora.com/docs/collect/setup/backend/services) guides. The lab does not mount host filesystems or collect server metrics.
- **Browser telemetry:** use [browser RUM](https://www.corridora.com/docs/collect/browser-rum) with a dedicated browser key. Keep server ingest credentials out of browser code. Add cross-origin trace propagation only with the site's intended CORS and privacy policy.
- **Sampling:** `always_on` is for the lab. The host examples use parent-based sampling with a 10% root ratio; adjust it for your traffic and verify overhead on the actual PHP workers.

## Remove the lab

From this example directory, remove only this Compose project's containers and disposable WordPress/database volumes:

```sh
docker compose down --volumes
```

This deletes the sample site and database. It does not remove instrumentation from an existing host; restore that host's previous prepend, environment, and extension configuration through its normal configuration management.

Source basis: [OpenTelemetry PHP autoloading](https://opentelemetry.io/docs/languages/php/sdk/), [WordPress instrumentation](https://github.com/open-telemetry/opentelemetry-php-contrib/tree/main/src/Instrumentation/Wordpress), [the upstream WordPress container example](https://github.com/open-telemetry/opentelemetry-php-contrib/tree/main/examples/instrumentation/Wordpress), and [PHP-FPM configuration](https://www.php.net/manual/en/install.fpm.configuration.php).
