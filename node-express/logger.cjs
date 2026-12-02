'use strict';

const { context } = require('@opentelemetry/api');
const { logs, SeverityNumber } = require('@opentelemetry/api-logs');
const logger = logs.getLogger('corridora.node-express.application', '1.0.0');

// A small structured application logger -> OTel bridge. Ordinary console.log
// calls are not forwarded. Adapt an existing logger at its supported bridge
// boundary instead of installing a second logger provider.
function write(level, message, attributes) {
  logger.emit({
    severityNumber: level === 'ERROR' ? SeverityNumber.ERROR : SeverityNumber.INFO,
    severityText: level,
    body: message,
    attributes,
    context: context.active(),
  });
}

module.exports = {
  info: (message, attributes = {}) => write('INFO', message, attributes),
  error: (message, attributes = {}) => write('ERROR', message, attributes),
};
