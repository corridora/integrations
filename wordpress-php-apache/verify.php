<?php

declare(strict_types=1);

// A real request and Collector -> Jaeger acceptance check; no Composer needed.
$options = getopt('', ['wordpress-url:', 'jaeger-url:', 'expect-service:']);
$wordpress = rtrim($options['wordpress-url'] ?? 'http://127.0.0.1:8080', '/');
$jaeger = rtrim($options['jaeger-url'] ?? 'http://127.0.0.1:16686', '/');
$service = $options['expect-service'] ?? 'wordpress-example';

function check(bool $condition, string $message): void
{
    if (!$condition) {
        throw new RuntimeException($message);
    }
}

function request(string $url, array $headers = []): string
{
    $context = stream_context_create(['http' => [
        'timeout' => 5,
        'ignore_errors' => true,
        'follow_location' => 0,
        'header' => implode("\r\n", $headers),
    ]]);
    $body = @file_get_contents($url, false, $context);
    check($body !== false, 'HTTP connection failed: ' . $url);
    check((bool) preg_match('/^HTTP\/\S+ 200(?:\s|$)/', $http_response_header[0] ?? ''),
        'Expected HTTP 200: ' . $url . ' (' . ($http_response_header[0] ?? 'no response') . ')');

    return $body;
}

try {
    foreach ([$wordpress, $jaeger] as $url) {
        $parts = parse_url($url);
        check(is_array($parts) && ($parts['scheme'] ?? '') === 'http'
            && in_array($parts['host'] ?? '', ['127.0.0.1', 'localhost', '[::1]'], true)
            && !isset($parts['user']) && !isset($parts['pass'])
            && !isset($parts['query']) && !isset($parts['fragment'])
            && empty($parts['path']), 'Use loopback HTTP base URLs for this disposable lab.');
    }

    $results = [];
    foreach (['/', '/?rest_route=/', '/wp-login.php'] as $path) {
        $traceId = bin2hex(random_bytes(16));
        $parentId = bin2hex(random_bytes(8));
        request($wordpress . $path, [
            'traceparent: 00-' . $traceId . '-' . $parentId . '-01',
            'Cache-Control: no-cache',
        ]);

        $deadline = microtime(true) + 45;
        $trace = null;
        do {
            try {
                $response = json_decode(request($jaeger . '/api/traces/' . $traceId), true, 512, JSON_THROW_ON_ERROR);
                $trace = $response['data'][0] ?? null;
            } catch (RuntimeException $error) {
                $trace = null; // Jaeger may not have received the batch yet.
            }
            if ($trace !== null) {
                break;
            }
            usleep(250_000);
        } while (microtime(true) < $deadline);

        check(is_array($trace), 'No exported trace reached Jaeger for ' . $path);
        $servers = [];
        $operations = [];
        foreach ($trace['spans'] ?? [] as $span) {
            check(($span['traceID'] ?? '') === $traceId, 'Incoming W3C trace ID was not preserved.');
            $process = $trace['processes'][$span['processID']] ?? [];
            check(($process['serviceName'] ?? '') === $service, 'Service identity mismatch.');
            $operations[] = $span['operationName'];
            $tags = array_column($span['tags'] ?? [], 'value', 'key');
            $isRemoteChild = count(array_filter($span['references'] ?? [], static fn ($reference) =>
                $reference['refType'] === 'CHILD_OF' && $reference['traceID'] === $traceId
                && $reference['spanID'] === $parentId)) === 1;
            if (($tags['span.kind'] ?? '') === 'server' && $isRemoteChild) {
                $servers[] = $span;
            }
        }
        check(count($servers) === 1, 'Expected one WordPress SERVER span with the incoming remote parent.');
        $server = $servers[0];
        check(($server['duration'] ?? 0) > 0, 'SERVER span duration is missing.');
        check(count(array_filter($server['references'] ?? [], static fn ($reference) =>
            $reference['refType'] === 'CHILD_OF' && $reference['traceID'] === $traceId
            && $reference['spanID'] === $parentId)) === 1, 'Remote parent context was not preserved.');
        check(in_array('wpdb.query', $operations, true), 'Automatic WordPress database spans are missing.');
        $results[] = ['path' => $path, 'traceId' => $traceId, 'spans' => count($operations)];
    }
    echo json_encode([
        'status' => 'passed', 'service' => $service, 'requests' => $results,
        'transport' => 'PHP OTLP/HTTP protobuf -> Collector -> Jaeger',
        'storedInCorridora' => false,
    ], JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR) . "\n";
} catch (Throwable $error) {
    fwrite(STDERR, 'FAIL: ' . $error->getMessage() . "\n");
    exit(1);
}
