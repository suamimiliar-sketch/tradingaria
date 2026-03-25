require('dotenv').config();
const axios = require('axios');
const crypto = require('crypto');

let _tapiNonce = Date.now();
async function callTAPI(method, params = {}) {
    const key = process.env.INDODAX_API_KEY;
    const secret = process.env.INDODAX_SECRET_KEY;
    if (!key || !secret) { console.log('NO KEY'); return null; }
    _tapiNonce++;
    const body = new URLSearchParams({ method, nonce: String(_tapiNonce), ...params });
    const sign = crypto.createHmac('sha512', secret).update(body.toString()).digest('hex');
    const result = await axios.post('https://indodax.com/tapi', body.toString(), {
        headers: { Key: key, Sign: sign, 'Content-Type': 'application/x-www-form-urlencoded' },
        timeout: 10000,
    });
    if (result.data && result.data.success === 1) return result.data.return;
    console.log('FAIL:', method, params.pair || '', JSON.stringify(result.data).slice(0,200));
    return null;
}

const sleep = (ms) => new Promise(r => setTimeout(r, ms));

(async () => {
    const pairs = ['btc_idr','eth_idr','sol_idr','doge_idr','trx_idr','moodeng_idr','pippin_idr'];
    for (const pair of pairs) {
        try {
            const data = await callTAPI('tradeHistory', { pair, count: '5', order: 'desc' });
            if (data && data.trades) {
                const t = Array.isArray(data.trades) ? data.trades : Object.values(data.trades);
                console.log(pair + ':', t.length, 'trades');
                if (t.length > 0) {
                    const first = t[0];
                    console.log('  currency:', first.currency, 'qty:', first[first.currency]);
                }
            } else {
                console.log(pair + ': no trades key or null');
            }
        } catch (e) {
            console.log(pair + ': ERROR', e.message.slice(0,80));
        }
        await sleep(300);
    }

    await sleep(300);
    const openData = await callTAPI('openOrders', {});
    if (openData && openData.orders) {
        console.log('Open orders keys:', Object.keys(openData.orders));
        for (const [k, v] of Object.entries(openData.orders)) {
            const arr = Array.isArray(v) ? v : Object.values(v);
            console.log(' ', k, ':', arr.length, 'orders');
        }
    } else {
        console.log('Open orders: null/empty');
    }
})().catch(e => console.error('FATAL:', e.message));
