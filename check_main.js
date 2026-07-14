const fs = require('fs');
const content = fs.readFileSync('C:\\x\\silvius-website\\templates\\admin.html', 'utf8');

// Extract the 4th script block (main init)
const scriptRegex = /<script>([\s\S]*?)<\/script>/g;
let match;
let scriptIndex = 0;
let targetScript = '';
while ((match = scriptRegex.exec(content)) !== null) {
    scriptIndex++;
    if (scriptIndex === 4) {
        targetScript = match[1];
        break;
    }
}

if (targetScript) {
    try {
        new Function(targetScript);
        console.log('Script 4 (main init): Syntax OK');
    } catch (e) {
        console.error('Script 4 Syntax error:', e.message);
        const lines = targetScript.split('\n');
        for (let i = 0; i < lines.length; i++) {
            try {
                new Function(lines.slice(0, i+1).join('\n'));
            } catch (e) {
                console.log('Error at line', i+1, ':', e.message);
                console.log('Line:', lines[i]);
                break;
            }
        }
    }
}