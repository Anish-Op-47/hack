const fs = require('fs');
const path = require('path');

const srcDir = path.join(__dirname, 'src');
const distDir = path.join(__dirname, 'dist');

if (!fs.existsSync(distDir)) {
  fs.mkdirSync(distDir, { recursive: true });
}

fs.copyFileSync(path.join(srcDir, 'main.js'), path.join(distDir, 'main.js'));
fs.copyFileSync(path.join(srcDir, 'preload.js'), path.join(distDir, 'preload.js'));

console.log('[copy-main] Copied main.js and preload.js to dist/');
