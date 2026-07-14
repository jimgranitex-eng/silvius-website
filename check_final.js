const fs = require('fs');
const content = fs.readFileSync('C:\\x\\silvius-website\\templates\\admin.html', 'utf8');

const ids = content.match(/id="([^"]+)"/g);
const idsClean = ids.map(id => id.match(/id="([^"]+)"/)[1]);
const counts = {};
idsClean.forEach(id => counts[id] = (counts[id] || 0) + 1);
const dupes = Object.entries(counts).filter(([k,v]) => v > 1);
console.log('Duplicate IDs:', dupes);
console.log('Total IDs:', idsClean.length);

const scriptRegex = /<script>([\s\S]*?)<\/script>/g;
let match;
let scriptContent = '';
let scriptIndex = 0;
while ((match = /<script>([\s\S]*?)<\/script>/g.exec(content)) !== null) {
    scriptContent += '\n// Script ' + (++scriptIndex) + '\n' + match[1];
}
try {
    new Function(scriptContent);
    console.log('Syntax check: PASSED');
} catch (e) {
    console.error('Syntax error:', e.message);
}