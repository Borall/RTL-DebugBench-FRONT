'use strict';

const submissionForm = byId('submission-form');
const lookupForm = byId('lookup-form');
let benchmark;

function showPage() {
    const tracking = location.hash === '#status';
    byId('new-run').hidden = tracking;
    byId('track-run').hidden = !tracking;
    byId(tracking ? 'new-tab' : 'status-tab').removeAttribute('aria-current');
    byId(tracking ? 'status-tab' : 'new-tab').setAttribute('aria-current', 'page');
}

function updateSourceType() {
    const zip = submissionForm.elements.method.value === 'zip';
    byId('zip-fields').hidden = !zip;
    byId('github-fields').hidden = zip;
    submissionForm.elements.source.disabled = !zip;
    submissionForm.elements.github.disabled = zip;
    submissionForm.elements.commit.disabled = zip;
}

async function loadBenchmark() {
    try {
        benchmark = await request('benchmark');
        byId('version').value = benchmark.version;
        byId('benchmark-title').textContent = benchmarkName(benchmark);
        byId('benchmark-meta').textContent = `Scoring version ${benchmark.scoring_version}`;
        byId('result-hint').textContent = `Upload one JSONL file with one diagnosis per task (${benchmark.tasks} records, up to ${benchmark.max_result_mb} MB). Each record needs task_id, candidate_ranking and bug_info.`;
        byId('source-label').textContent = `Source archive (ZIP, up to ${benchmark.max_source_mb} MB)`;
        byId('demo-downloads').hidden = !benchmark.demo;
        byId('benchmark-loading').hidden = true;
        byId('submit-layout').hidden = false;
    } catch (error) {
        message('benchmark-loading', error.message);
    }
}

function showRecord(record) {
    const summary = node('article', null, 'paper plain');
    renderSummary(summary, record);
    if (record.history?.length) {
        summary.append(node('h4', 'Review history'));
        for (const event of record.history) {
            const line = node('p', new Date(event.created_at).toLocaleString() + ' · ' + statusLabels[event.status], 'hint');
            if (event.note) line.append(node('br'), document.createTextNode(event.note));
            summary.append(line);
        }
    }
    byId('lookup-results').replaceChildren(summary);
}

function showReceipt(receipt, submission) {
    byId('receipt-panel').hidden = false;
    byId('receipt').value = receipt;
    byId('lookup-receipt').value = receipt;
    message('lookup-error');
    message('copy-status');
    showRecord(submission);
    location.hash = 'status';
    showPage();
    byId('receipt-heading').focus();
    window.scrollTo(0, 0);
}

submissionForm.addEventListener('submit', async event => {
    event.preventDefault();
    const button = byId('submit-run');
    if (button.disabled) return;
    message('submit-error');
    button.disabled = true;
    button.textContent = 'Scoring…';
    try {
        checkUpload(byId('results'), benchmark.max_result_mb);
        if (!byId('source').disabled) checkUpload(byId('source'), benchmark.max_source_mb);
        const data = new FormData(submissionForm);
        data.delete('method');
        for (const key of ['agent', 'team', 'model', 'instructions', 'github', 'commit']) {
            if (!data.has(key)) continue;
            data.set(key, data.get(key).trim());
            if (!data.get(key)) {
                submissionForm.elements[key].focus();
                throw new Error('Complete all required fields.');
            }
        }
        const response = await request('submissions', { method: 'POST', body: data });
        submissionForm.reset();
        byId('version').value = benchmark.version;
        updateSourceType();
        showReceipt(response.receipt, response.submission);
    } catch (error) {
        message('submit-error', error.message);
    } finally {
        button.disabled = false;
        button.textContent = 'Submit for scoring';
    }
});

lookupForm.addEventListener('submit', async event => {
    event.preventDefault();
    const button = lookupForm.querySelector('button');
    if (button.disabled) return;
    const input = byId('lookup-receipt');
    const token = input.value.trim();
    if (!token) return message('lookup-error', 'Enter the receipt from your submission.');
    message('lookup-error');
    byId('lookup-results').replaceChildren();
    button.disabled = true;
    input.readOnly = true;
    try {
        const record = await request('status', { token });
        showRecord(record);
    } catch (error) {
        message('lookup-error', error.message);
    } finally {
        button.disabled = false;
        input.readOnly = false;
    }
});

byId('lookup-receipt').addEventListener('input', () => {
    byId('lookup-results').replaceChildren();
    message('lookup-error');
    byId('receipt-panel').hidden = byId('receipt').value !== byId('lookup-receipt').value || !byId('receipt').value;
});

byId('save-receipt').addEventListener('click', () => {
    saveFile(new Blob([byId('receipt').value], { type: 'text/plain' }), 'rtl-debugbench-receipt.txt');
});

byId('copy-receipt').addEventListener('click', async () => {
    try {
        await navigator.clipboard.writeText(byId('receipt').value);
        message('copy-status', 'Receipt copied.');
    } catch {
        byId('receipt').select();
        message('copy-status', 'Press Ctrl+C or ⌘C to copy the selected receipt.');
    }
});

byId('demo-fill').addEventListener('click', async () => {
    if (byId('demo-fill').disabled) return;
    if ((byId('source').files.length || byId('results').files.length || submissionForm.elements.agent.value) &&
        !confirm('Replace your current form with the demo submission?')) return;
    byId('demo-fill').disabled = true;
    message('submit-error');
    try {
        const files = await Promise.all(['results', 'source'].map(kind => request('demo/' + kind, { asFile: true })));
        for (const [i, id] of ['results', 'source'].entries()) {
            const transfer = new DataTransfer();
            transfer.items.add(new File([files[i]], i ? 'agent.zip' : 'demo-results.jsonl'));
            byId(id).files = transfer.files;
        }
    } catch (error) {
        message('submit-error', error.message + ' Download the samples and select both files manually.');
        byId('submit-error').scrollIntoView();
        return;
    } finally {
        byId('demo-fill').disabled = false;
    }
    const fields = submissionForm.elements;
    fields.agent.value = 'SignalCheck';
    fields.model.value = 'Rule-based';
    fields.team.value = 'Local demo';
    fields.instructions.value = 'python agent.py tasks.jsonl results.jsonl';
    fields.method.value = 'zip';
    updateSourceType();
    byId('results').focus();
});

for (const option of submissionForm.querySelectorAll('[name="method"]')) {
    option.addEventListener('change', updateSourceType);
}
window.addEventListener('hashchange', showPage);
updateSourceType();
showPage();
loadBenchmark();
