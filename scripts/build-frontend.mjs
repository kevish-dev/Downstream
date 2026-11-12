import {cpSync,mkdirSync,readFileSync,writeFileSync,rmSync} from 'node:fs';
const base=process.env.DOWNSTREAM_BACKEND_URL || '';
if(process.env.VERCEL && !base)throw new Error('Set DOWNSTREAM_BACKEND_URL to your deployed HTTPS backend origin before deploying the frontend');
if(base){const u=new URL(base);if(u.protocol!=='https:'||u.username||u.password||u.pathname!=='/'||u.search||u.hash)throw new Error('DOWNSTREAM_BACKEND_URL must be an HTTPS origin without credentials or a path');}
rmSync('dist',{recursive:true,force:true});mkdirSync('dist/static',{recursive:true});
cpSync('downstream/static','dist/static',{recursive:true});
writeFileSync('dist/index.html',readFileSync('downstream/static/index.html'));
writeFileSync('dist/static/config.js','window.DOWNSTREAM_CONFIG = '+JSON.stringify({backendUrl:base})+';\n');
console.log('Frontend exported. '+(base?'Backend: '+base:'Set DOWNSTREAM_BACKEND_URL for a hosted deployment.'));
