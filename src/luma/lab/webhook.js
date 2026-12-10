// Luma webhook media type for Zabbix 7.x/8.x. Signs the body with HMAC-SHA256 so the Luma
// ingestion endpoint can authenticate the sender and reject replays.
var p = JSON.parse(value);
var tags = [];
try { tags = JSON.parse(p.tags || '[]'); } catch (e) { tags = []; }
var occurred = new Date().toISOString();
if (p.status === 'PROBLEM' && /^\d{4}\.\d{2}\.\d{2}$/.test(p.date) && /^\d{2}:\d{2}:\d{2}$/.test(p.time)) {
    occurred = p.date.replace(/\./g, '-') + 'T' + p.time + 'Z';
}
var body = JSON.stringify({
    event_id: String(p.event_id),
    status: p.status === 'PROBLEM' ? 'PROBLEM' : 'RESOLVED',
    severity: p.severity,
    host: p.host,
    name: p.name,
    occurred_at: occurred,
    tags: tags.map(function (t) { return { tag: String(t.tag), value: String(t.value || '') }; })
});
var ts = String(Math.floor(Date.now() / 1000));
var nonce = 'zbx-' + p.event_id + '-' + ts + '-' + Math.floor(Math.random() * 1e12);
var sig = 'v1=' + hmac('sha256', p.secret, ts + '.' + nonce + '.' + body);
var req = new HttpRequest();
req.addHeader('Content-Type: application/json');
req.addHeader('X-Luma-Timestamp: ' + ts);
req.addHeader('X-Luma-Nonce: ' + nonce);
req.addHeader('X-Luma-Signature: ' + sig);
req.post(p.url, body);
if (req.getStatus() !== 202) {
    throw 'Luma rejected the event: HTTP ' + req.getStatus();
}
return 'OK';
