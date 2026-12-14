'use strict';

const metrics = [
    ['f1', 'F1'], ['precision', 'Precision'], ['recall', 'Recall'],
    ['mean_line_iou', 'Line IoU'], ['type_accuracy', 'Type acc.'],
    ['hit_at_1', 'Hit@1'], ['hit_at_5', 'Hit@5'],
];
let runs = [];
let order = 'f1';
let descending = true;

function renderBoard() {
    const head = byId('columns');
    const rows = byId('runs');
    head.replaceChildren();
    rows.replaceChildren();
    for (const title of ['#', 'Agent / Team', 'Model']) head.append(node('th', title));
    for (const [key, title] of metrics) {
        const th = node('th');
        const selected = order === key;
        if (selected) th.setAttribute('aria-sort', descending ? 'descending' : 'ascending');
        const button = node('button', title + (selected ? descending ? ' ↓' : ' ↑' : ''));
        button.addEventListener('click', () => {
            descending = order !== key || !descending;
            order = key;
            renderBoard();
            byId('columns').querySelector('[aria-sort] button').focus();
        });
        th.append(button);
        head.append(th);
    }
    head.append(node('th', 'Published'));
    const sorted = runs.slice().sort((a, b) => (b.score[order] - a.score[order]) * (descending ? 1 : -1));
    for (const run of sorted) {
        const row = rows.insertRow();
        row.insertCell().textContent = run.rank;
        row.insertCell().append(node('strong', run.agent), node('small', run.team));
        row.insertCell().textContent = run.model;
        for (const [key] of metrics) {
            const value = run.score[key];
            const cell = row.insertCell();
            cell.textContent = key === 'mean_line_iou' ? value.toFixed(4) : percent(value);
            if (key === 'f1') {
                const bar = node('span', null, 'result-bar');
                bar.style.setProperty('--score', percent(value));
                cell.append(bar);
            }
        }
        row.insertCell().textContent = run.updated_at.slice(0, 10);
    }
    byId('empty').hidden = !!runs.length;
    byId('board').hidden = !runs.length;
}

async function loadBoard() {
    byId('refresh').disabled = true;
    message('board-error');
    try {
        const { benchmark, items } = await request('leaderboard');
        byId('edition').textContent = benchmarkName(benchmark);
        byId('demo-info').hidden = !benchmark.demo;
        byId('count').textContent = items.length + (items.length === 1 ? ' published run' : ' published runs');
        runs = items;
        runs.forEach((item, i) => {
            item.rank = i && item.score.f1 === runs[i - 1].score.f1 ? runs[i - 1].rank : i + 1;
        });
        renderBoard();
    } catch (error) {
        message('board-error', error.message);
    } finally {
        byId('refresh').disabled = false;
    }
}

byId('refresh').addEventListener('click', loadBoard);
loadBoard();
