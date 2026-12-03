<?php

declare(strict_types=1);

// This file is copied to the server with the settings path filled by setup.sh.
// The settings contain a loopback Collector URL, never the Corridora ingest key.
try {
    $settings = json_decode(file_get_contents('__SETTINGS_FILE__'), true, 512, JSON_THROW_ON_ERROR);
    foreach ($settings['environment'] as $name => $value) {
        putenv($name . '=' . $value);
    }
    if ($settings['previous_prepend'] !== '') {
        require_once $settings['previous_prepend'];
    }
    require_once $settings['autoload'];
} catch (Throwable $error) {
    // Do not expose exporter configuration or interrupt the existing site.
    error_log('Corridora: PHP collection could not initialize; inspect the server installation.');
}
