/*
 * Busy state for slow forms (upload, retry).
 * Any <form data-busy-text="..."> gets its submit button disabled, a spinner,
 * and the given text once the browser has accepted the submission. A second
 * click or Enter press is ignored, so the document cannot be sent twice while
 * the blockchain call is still running.
 */
(function () {
    'use strict';

    function setBusy(form) {
        var btn = form.querySelector('button[type="submit"]');
        if (btn) {
            btn.dataset.originalLabel = btn.textContent;
            btn.disabled = true;
            btn.classList.add('is-busy');
            btn.textContent = '';
            var spinner = document.createElement('span');
            spinner.className = 'dash-spinner';
            spinner.setAttribute('aria-hidden', 'true');
            btn.appendChild(spinner);
            btn.appendChild(document.createTextNode(form.dataset.busyText || 'Working\u2026'));
        }
        // Stop the user from cancelling or closing the pop-up mid-upload.
        form.querySelectorAll('[data-close-modal]').forEach(function (el) {
            el.disabled = true;
        });
        form.setAttribute('aria-busy', 'true');
    }

    function clearBusy(form) {
        var btn = form.querySelector('button[type="submit"]');
        if (btn && btn.dataset.originalLabel !== undefined) {
            btn.disabled = false;
            btn.classList.remove('is-busy');
            btn.textContent = btn.dataset.originalLabel;
        }
        form.querySelectorAll('[data-close-modal]').forEach(function (el) {
            el.disabled = false;
        });
        form.removeAttribute('aria-busy');
        delete form.dataset.submitting;
    }

    document.querySelectorAll('form[data-busy-text]').forEach(function (form) {
        form.addEventListener('submit', function (e) {
            if (form.dataset.submitting === 'true') {
                e.preventDefault();
                return;
            }
            form.dataset.submitting = 'true';
            setBusy(form);
        });
    });

    // Back button restores the page from cache with buttons still disabled.
    window.addEventListener('pageshow', function (e) {
        if (!e.persisted) { return; }
        document.querySelectorAll('form[data-busy-text]').forEach(clearBusy);
    });
})();

/* Copy-link buttons: <button data-copy="/detail/<hash>/"> */
(function () {
    'use strict';
    document.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-copy]');
        if (!btn) { return; }
        var url = window.location.origin + btn.dataset.copy;
        var done = function () {
            var old = btn.textContent;
            btn.textContent = 'Copied';
            setTimeout(function () { btn.textContent = old; }, 1500);
        };
        if (navigator.clipboard) {
            navigator.clipboard.writeText(url).then(done, function () { window.prompt('Copy this link:', url); });
        } else {
            window.prompt('Copy this link:', url);
        }
    });
})();

/* Print-sheet and revoke pop-ups (opened from the row actions) */
(function () {
    'use strict';
    function $(id) { return document.getElementById(id); }
    if (!$('print-modal')) { return; }

    function openPrint(url) {
        var preview = $('print-preview'), go = $('print-go');
        preview.textContent = 'Loading\u2026';
        go.disabled = true;
        $('print-modal').showModal();
        fetch(url + '?fragment=1', { credentials: 'same-origin' })
            .then(function (r) { if (!r.ok) { throw new Error(); } return r.text(); })
            .then(function (html) { preview.innerHTML = html; go.disabled = false; })
            .catch(function () { preview.textContent = 'Could not load the sheet. Close this and try again.'; });
    }

    document.addEventListener('click', function (e) {
        var p = e.target.closest('[data-print-url]');
        if (p) { openPrint(p.dataset.printUrl); return; }
        var r = e.target.closest('[data-revoke-url]');
        if (r) {
            $('revoke-title').textContent = '\u201C' + r.dataset.title + '\u201D';
            $('revoke-form').action = r.dataset.revokeUrl;
            $('revoke-reason').value = '';
            $('revoke-modal').showModal();
            return;
        }
        var c = e.target.closest('[data-close-modal]');
        if (c && c.closest('dialog')) { c.closest('dialog').close(); }
        if (e.target.matches('dialog.dash-modal')) { e.target.close(); }
    });

    $('print-go').addEventListener('click', function () {
        $('print-area').innerHTML = $('print-preview').innerHTML;
        document.body.classList.add('is-printing');
        window.print();
    });
    window.addEventListener('afterprint', function () {
        document.body.classList.remove('is-printing');
        $('print-area').innerHTML = '';
    });
})();

/* Verify pop-up: submits in the background and shows the result inside the pop-up */
(function () {
    'use strict';
    function $(id) { return document.getElementById(id); }
    var modal = $('verify-modal');
    if (!modal) { return; }
    var form = $('verify-form'), out = $('verify-result'), body = $('verify-result-body');

    function showForm() {
        out.style.display = 'none';
        form.style.display = '';
    }
    function resetAll() {
        showForm();
        body.textContent = '';
        document.querySelectorAll('form[data-verify-form]').forEach(function (f) { f.reset(); });
    }

    function run(f) {
        form.style.display = 'none';
        out.style.display = '';
        body.textContent = 'Checking the blockchain\u2026';
        if (!modal.open) { modal.showModal(); }
        fetch(f.action, {
            method: 'POST',
            body: new FormData(f),
            headers: { 'X-Requested-With': 'XMLHttpRequest' },
            credentials: 'same-origin'
        })
            .then(function (r) { if (!r.ok) { throw new Error(); } return r.text(); })
            .then(function (html) { body.innerHTML = html; })
            .catch(function () { body.textContent = 'Could not reach the server. Please try again.'; });
    }

    document.querySelectorAll('form[data-verify-form]').forEach(function (f) {
        f.addEventListener('submit', function (e) { e.preventDefault(); run(f); });
    });
    $('verify-again').addEventListener('click', function () { resetAll(); $('vm-hash').focus(); });
    modal.addEventListener('close', resetAll);
})();