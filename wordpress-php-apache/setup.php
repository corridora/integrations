<?php

declare(strict_types=1);

// Initialize only the disposable Compose database. Never run against a real site.
if (PHP_SAPI !== 'cli' || getenv('WORDPRESS_DB_HOST') !== 'database:3306') {
    fwrite(STDERR, "This setup is only for the disposable Compose lab.\n");
    exit(1);
}

define('WP_INSTALLING', true);
$siteUrl = getenv('WORDPRESS_SITE_URL') ?: 'http://localhost:8080';
$parts = parse_url($siteUrl);
if (!is_array($parts) || ($parts['scheme'] ?? '') !== 'http'
    || !in_array($parts['host'] ?? '', ['localhost', '127.0.0.1', '[::1]'], true)
    || isset($parts['user']) || isset($parts['pass']) || isset($parts['query'])
    || isset($parts['fragment']) || !empty($parts['path'])) {
    fwrite(STDERR, "Use a loopback HTTP base URL for the disposable site.\n");
    exit(1);
}
$_SERVER['HTTP_HOST'] = $parts['host'] . (isset($parts['port']) ? ':' . $parts['port'] : '');
$_SERVER['REQUEST_URI'] = '/';
require '/var/www/html/wp-load.php';
require '/var/www/html/wp-admin/includes/upgrade.php';
add_filter('pre_wp_mail', '__return_false'); // Disposable initialization must not send mail.

if (!is_blog_installed()) {
    wp_install(
        'Corridora WordPress example',
        'example-admin',
        'admin@example.invalid',
        false,
        '',
        wp_generate_password(32)
    );
}
update_option('home', $siteUrl);
update_option('siteurl', $siteUrl);

printf("WordPress %s installed; lab admin password is randomly generated.\n", $wp_version);
