// qr_scanner.js - camera QR scanner for the verify form
//
// How it works:
//   1. Any button with data-qr-scan opens a camera pop-up.
//   2. We read video frames and decode the QR code in the browser.
//   3. The QR code holds a URL like .../file/<64-char hash>/ -> we pull the hash out
//      and put it in the form's hash_value box.
//   4. The verifier still has to upload the file: the scan only saves typing the code.
//
// The video never leaves the browser. Nothing is uploaded or stored.

(function () {
    'use strict';

    // Fallback decoder, only loaded when the browser has no built-in QR detector.
    // For an offline demo, download this file into /static/ and point this to it.
    var JSQR_SRC = 'https://cdn.jsdelivr.net/npm/jsqr@1.4.0/dist/jsQR.js';

    var HASH_RE = /\b[a-f0-9]{64}\b/i;   // a SHA-256 hash is exactly 64 hex characters
    var SCAN_EVERY_MS = 150;             // ~6 scans per second is plenty for a QR code
    var MAX_WIDTH = 640;                 // shrink frames before decoding so it stays fast

    var dialog, video, statusEl, canvas, ctx;
    var stream = null;
    var detector = null;                 // native BarcodeDetector, if the browser has one
    var targetInput = null;              // the hash_value box we fill in
    var scanning = false;
    var decoding = false;                // true while a frame is being decoded
    var lastTick = 0;
    var session = 0;                     // changes on every open, so late async results can be ignored
    var jsqrPromise = null;

    // ---------- pop-up UI (built once, the first time it is needed) ----------

    function buildDialog() {
        if (dialog) { return; }

        var style = document.createElement('style');
        style.textContent =
            '.qs-dialog { width: min(480px, 94vw); padding: 0; border: 0; border-radius: 12px; box-shadow: 0 20px 50px rgba(0,0,0,.35); }' +
            '.qs-dialog::backdrop { background: rgba(10, 20, 40, .6); }' +
            '.qs-box { padding: 18px; font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; color: #1a202c; }' +
            '.qs-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }' +
            '.qs-head h2 { margin: 0; font-size: 20px; }' +
            '.qs-x { padding: 0 6px; font-size: 26px; line-height: 1; color: #718096; background: none; border: 0; cursor: pointer; }' +
            '.qs-view { position: relative; overflow: hidden; background: #000; border-radius: 10px; aspect-ratio: 4 / 3; }' +
            '.qs-view video { display: block; width: 100%; height: 100%; object-fit: cover; }' +
            '.qs-frame { position: absolute; inset: 18%; border: 3px solid rgba(255,255,255,.85); border-radius: 12px; pointer-events: none; }' +
            '.qs-status { min-height: 20px; margin: 12px 0 0; font-size: 14px; color: #4a5568; }' +
            '.qs-status.qs-bad { color: #b91c1c; }' +
            '.qs-actions { display: flex; justify-content: flex-end; margin-top: 12px; }' +
            '.qs-cancel { padding: 9px 18px; font: 600 14px system-ui, sans-serif; color: #1a202c; background: #fff; border: 1px solid #cbd5e0; border-radius: 8px; cursor: pointer; }' +
            '.qs-note { display: block; margin-top: 6px; font-size: 13px; color: #166534; }';
        document.head.appendChild(style);

        dialog = document.createElement('dialog');
        dialog.className = 'qs-dialog';
        dialog.innerHTML =
            '<div class="qs-box">' +
                '<div class="qs-head"><h2>Scan QR code</h2>' +
                '<button type="button" class="qs-x" aria-label="Close">&times;</button></div>' +
                '<div class="qs-view"><video playsinline muted></video><div class="qs-frame"></div></div>' +
                '<p class="qs-status" aria-live="polite"></p>' +
                '<div class="qs-actions"><button type="button" class="qs-cancel">Cancel</button></div>' +
            '</div>';
        document.body.appendChild(dialog);

        video = dialog.querySelector('video');
        statusEl = dialog.querySelector('.qs-status');
        canvas = document.createElement('canvas');
        ctx = canvas.getContext('2d', { willReadFrequently: true });

        dialog.querySelector('.qs-x').addEventListener('click', function () { dialog.close(); });
        dialog.querySelector('.qs-cancel').addEventListener('click', function () { dialog.close(); });
        dialog.addEventListener('click', function (e) { if (e.target === dialog) { dialog.close(); } });
        // 'close' fires for every way the pop-up can close (button, Esc, backdrop, code),
        // so this is the one place where the camera is switched off.
        dialog.addEventListener('close', stopCamera);
    }

    function setStatus(text, isError) {
        statusEl.textContent = text;
        statusEl.classList.toggle('qs-bad', !!isError);
    }

    // ---------- camera ----------

    function stopCamera() {
        scanning = false;
        session++;                                   // cancels any camera request still in progress
        if (stream) {
            stream.getTracks().forEach(function (t) { t.stop(); });   // turns the camera light off
            stream = null;
        }
        if (video) { video.srcObject = null; }
    }

    function cameraErrorText(err) {
        switch (err && err.name) {
            case 'NotAllowedError':
            case 'SecurityError':
                return 'Camera permission was denied. Allow camera access in the browser, or type the code instead.';
            case 'NotFoundError':
            case 'OverconstrainedError':
                return 'No camera was found on this device. Type the code instead.';
            case 'NotReadableError':
                return 'The camera is being used by another app. Close it and try again.';
            default:
                return 'Could not start the camera. Type the code instead.';
        }
    }

    // ---------- decoding ----------

    function loadJsQR() {
        if (window.jsQR) { return Promise.resolve(); }
        if (!jsqrPromise) {
            jsqrPromise = new Promise(function (resolve, reject) {
                var s = document.createElement('script');
                s.src = JSQR_SRC;
                s.onload = resolve;
                s.onerror = function () { jsqrPromise = null; reject(new Error('jsQR failed to load')); };
                document.head.appendChild(s);
            });
        }
        return jsqrPromise;
    }

    function decodeFrame() {
        // Path 1: the browser's built-in detector (fast, no library).
        if (detector) {
            return detector.detect(video).then(function (codes) {
                return codes.length ? codes[0].rawValue : null;
            });
        }
        // Path 2: draw the frame on a canvas and let jsQR read the pixels.
        var w = video.videoWidth, h = video.videoHeight;
        if (!w || !h) { return Promise.resolve(null); }
        var scale = Math.min(1, MAX_WIDTH / w);
        canvas.width = Math.round(w * scale);
        canvas.height = Math.round(h * scale);
        ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
        var img = ctx.getImageData(0, 0, canvas.width, canvas.height);
        var found = window.jsQR(img.data, img.width, img.height, { inversionAttempts: 'dontInvert' });
        return Promise.resolve(found ? found.data : null);
    }

    function tick(now) {
        if (!scanning) { return; }
        requestAnimationFrame(tick);
        if (decoding || now - lastTick < SCAN_EVERY_MS || video.readyState < 2) { return; }
        lastTick = now;
        decoding = true;
        var mySession = session;
        decodeFrame().then(function (text) {
            if (mySession === session) { handleText(text); }   // ignore results from a closed scanner
        }).catch(function () { /* a bad frame is not an error, try the next one */ })
          .then(function () { decoding = false; });
    }

    function handleText(text) {
        if (!text || !scanning) { return; }

        var match = text.match(HASH_RE);
        if (!match) {
            // some other QR code (a website, a wifi code...). Keep scanning.
            setStatus('That QR code is not a BlockQR document. Try another one.', true);
            return;
        }

        // Fill the box. The hash is lowercase because the server compares lowercase.
        targetInput.value = match[0].toLowerCase();
        targetInput.dispatchEvent(new Event('input', { bubbles: true }));
        showNote(targetInput, 'Code filled from the QR code. Now upload the original file.');

        dialog.close();   // also triggers stopCamera()

        // move the verifier to the next required step
        var form = targetInput.form;
        var fileInput = form && form.querySelector('input[type="file"]');
        if (fileInput) { fileInput.focus(); }
    }

    function showNote(input, text) {
        var note = input.parentNode.querySelector('.qs-note');
        if (!note) {
            note = document.createElement('small');
            note.className = 'qs-note';
            input.insertAdjacentElement('afterend', note);
        }
        note.textContent = text;
    }

    // ---------- open ----------

    async function openScanner(input) {
        targetInput = input;
        buildDialog();
        stopCamera();                                 // clean start, also bumps the session number
        var mySession = session;
        setStatus('Starting camera...');
        dialog.showModal();

        // getUserMedia only works on https:// pages or on localhost
        if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
            setStatus('The camera needs a secure page (https:// or localhost). Type the code instead.', true);
            return;
        }

        var newStream;
        try {
            // facingMode "environment" = back camera on phones; laptops just use their webcam
            newStream = await navigator.mediaDevices.getUserMedia({
                video: { facingMode: { ideal: 'environment' } },
                audio: false
            });
        } catch (err) {
            setStatus(cameraErrorText(err), true);
            return;
        }

        // the user closed the pop-up while the permission prompt was open
        if (mySession !== session || !dialog.open) {
            newStream.getTracks().forEach(function (t) { t.stop(); });
            return;
        }

        stream = newStream;
        video.srcObject = stream;
        try { await video.play(); } catch (e) { /* autoplay rules, the frames still arrive */ }

        // pick the decoder
        detector = null;
        if ('BarcodeDetector' in window) {
            try { detector = new window.BarcodeDetector({ formats: ['qr_code'] }); } catch (e) { detector = null; }
        }
        if (!detector) {
            try {
                await loadJsQR();
            } catch (e) {
                setStatus('Could not load the QR decoder. Check the internet connection, or type the code instead.', true);
                return;
            }
            if (mySession !== session) { return; }
        }

        setStatus('Point the camera at the QR code.');
        scanning = true;
        requestAnimationFrame(tick);
    }

    // ---------- wiring ----------

    // Event delegation: works for buttons that are added later (pop-ups, AJAX content).
    document.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-qr-scan]');
        if (!btn) { return; }
        e.preventDefault();
        var form = btn.closest('form');
        var input = form && form.querySelector('input[name="hash_value"]');
        if (input) { openScanner(input); }
    });

    // switch the camera off if the tab is hidden (user switched app or tab)
    document.addEventListener('visibilitychange', function () {
        if (document.hidden && dialog && dialog.open) { dialog.close(); }
    });
})();
