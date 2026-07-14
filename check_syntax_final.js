const fs = require('fs');
const content = fs.readFileSync('C:\\x\\silvius-website\\templates\\admin.html', 'utf8');

// Extract script tags
const scriptRegex = /<script>([\s\S]*?)<\/script>/g;
let match;
let scriptContent = '';
let scriptIndex = 0;
while ((match = scriptRegex.exec(content)) !== null) {
    scriptContent += `\n// Script ${++scriptIndex}\n` + match[1];
}

// Find the error location
const lines = scriptContent.split('\n');
for (let i = 0; i < lines.length; i++) {
    try {
        new Function(lines.slice(0, i+1).join('\n'));
    } catch (e) {
        console.log('Error at line', i+1, ':', e.message);
        console.log('Line:', lines[i]);
        break;
    }
}