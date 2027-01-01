// For `npm start` while developing: the API runs with `python -m trade_performer.api`. It answers only to its own address, so the request gets that address here.
const address = 'http://localhost:8600';

export default { '/api': { target: address, changeOrigin: true, headers: { origin: address } } };
