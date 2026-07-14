const fs = require('fs');
const content = fs.readFileSync('templates/admin.html', 'utf8');
const ids = content.match(/id="([^"]+)"/g);
const idsClean = ids.map(id => id.match(/id="([^"]+)"/)[1]);
const counts = {};
idsClean.forEach(id => counts[id] = (counts[id] || 0) + 1);
const dupes = Object.entries(counts).filter(([k,v]) => v > 1);
console.log('Duplicate IDs:', dupes);
console.log('Total IDs:', idsClean.length);