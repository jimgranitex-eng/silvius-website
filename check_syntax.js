const fs = require('fs');
const content = fs.readFileSync('C:\\x\\silvius-website\\app.py', 'utf8');
const lines = content.split('\n');

let inString = false;
let stringChar = '';
let parenCount = 0;
let braceCount = 0;
let bracketCount = 0;

for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    for (let j = 0; j < line.length; j++) {
        const ch = line[j];
        const next = line[j+1];
        
        if (!inString) {
            if (ch === '"' || ch === "'") {
                inString = true;
                stringChar = ch;
            } else if (ch === '(') parenCount++;
            else if (ch === ')') parenCount--;
            else if (ch === '{') braceCount++;
            else if (ch === '}') braceCount--;
            else if (ch === '[') bracketCount++;
            else if (ch === ']') bracketCount--;
        } else {
            if (ch === stringChar && (j === 0 || line[j-1] !== '\\')) {
                inString = false;
            }
        }
    }
    
    console.log('Paren count:', parenCount);
    console.log('Brace count:', braceCount);
    console.log('Bracket count:', bracketCount);
    
    if (parenCount !== 0) console.log('ERROR: Unbalanced parentheses');
    if (braceCount !== 0) console.log('ERROR: Unbalanced braces');
    if (bracketCount !== 0) console.log('ERROR: Unbalanced brackets');