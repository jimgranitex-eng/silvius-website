const fs = require('fs');
const content = fs.readFileSync('C:\\x\\silvius-website\\app.py', 'utf8');

// Just check the last few lines for syntax issues
const lines = content.split('\n');
const lastLines = lines.slice(-50);
console.log('Last 50 lines:');
lastLines.forEach((line, i) => {
    console.log((5800 + i) + ': ' + line);
});