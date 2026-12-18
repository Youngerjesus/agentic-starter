const fs = require('fs');
const path = require('path');

// Structural checks only. No LLM invocation or semantic acceptance verdict.
module.exports = class StaticSkillProvider {
  id() { return 'consultation-static-structure'; }
  async callApi(check) {
    const root = path.resolve(__dirname, '../../../..');
    const records = [];
    for (const port of ['.codex', '.claude']) {
      for (const name of ['architecture', 'system-design', 'multi-model-consultation']) {
        const file = path.join(root, port, 'skills', name, 'SKILL.md');
        const text = fs.readFileSync(file, 'utf8');
        const links = [...text.matchAll(/\]\(([^)]+)\)/g)].map(m => m[1]);
        records.push({port, name, text, links, file});
      }
    }
    let passed;
    if (check === 'frontmatter') {
      passed = records.every(r => r.text.startsWith('---\nname: ' + r.name + '\ndescription: ') && r.text.split('\n')[2].length > 30);
    } else if (check === 'links') {
      passed = records.every(r => r.links.length > 0 && r.links.every(link => fs.existsSync(path.resolve(path.dirname(r.file), link))));
    } else if (check === 'port-parity') {
      passed = ['architecture', 'system-design', 'multi-model-consultation'].every(name => {
        const pair = records.filter(r => r.name === name);
        return pair[0].text.replaceAll('Codex Root', 'Invoking Root') === pair[1].text.replaceAll('Claude Root', 'Invoking Root');
      });
    } else if (check === 'runbook-parity') {
      const a = fs.readFileSync(path.join(root, '.codex/skills/multi-model-consultation/references/cli-consultation.md'), 'utf8');
      const b = fs.readFileSync(path.join(root, '.claude/skills/multi-model-consultation/references/cli-consultation.md'), 'utf8');
      passed = a === b;
    } else {
      return {error: 'unknown structural check'};
    }
    return {output: JSON.stringify({check, passed, documents: records.length, evidence: 'static-only; no instruction execution'})};
  }
};
