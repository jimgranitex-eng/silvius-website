const fs = require('fs');
const content = fs.readFileSync('C:\\x\\silvius-website\\templates\\admin.html', 'utf8');

// Just check the first few script blocks for syntax
const scriptRegex = /<script>([\s\S]*?)<\/script>/g;
let match;
let scriptContent = '';
let scriptIndex = 0;
let totalLength = 0;
while ((match = /<script>([\s\S]*?)<\/script>/g.exec(content)) !== null) {
    scriptIndex++;
    const script = match[1];
    totalLength += script.length;
    if (totalLength > 50000) break;
    scriptContent += '\n// Script ' + scriptIndex + '\n' + script;
    if (scriptIndex >= 3) break;
}
try {
    new Function(scriptContent);
    console.log('First 3 scripts: Syntax OK');
} catch (e) {
    console.error('Syntax error in first scripts:', e.message);
}