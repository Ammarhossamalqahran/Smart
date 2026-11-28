(() => {
  'use strict';

  const body = document.body;
  const page = body.dataset.page;
  const csrfToken = body.dataset.csrf || document.querySelector('meta[name="csrf-token"]')?.content || '';

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, (char) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[char]));
  }

  function showToast(message, type = 'success') {
    let host = document.querySelector('.toast-host');
    if (!host) {
      host = document.createElement('div');
      host.className = 'toast-host';
      host.setAttribute('aria-live', 'polite');
      document.body.append(host);
    }
    const toast = document.createElement('div');
    toast.className = `toast${type === 'error' ? ' error' : ''}`;
    toast.textContent = message;
    host.append(toast);
    window.setTimeout(() => toast.remove(), 4500);
  }

  function setConnection(online) {
    const state = document.getElementById('connection-state');
    if (!state) return;
    state.classList.toggle('online', online);
    state.classList.toggle('offline', !online);
    const label = state.querySelector('span:last-child');
    if (label) label.textContent = online ? 'Live connection' : 'Reconnecting…';
  }

  async function fetchJson(url, options = {}) {
    const headers = new Headers(options.headers || {});
    if (options.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
    if (options.method && options.method.toUpperCase() !== 'GET') headers.set('X-CSRFToken', csrfToken);
    const response = await fetch(url, { credentials: 'same-origin', ...options, headers });
    let data = {};
    try { data = await response.json(); } catch (_error) { /* Non-JSON responses get a generic message below. */ }
    if (!response.ok) {
      const error = new Error(data.message || data.error || `Request failed (${response.status}).`);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  // Account tabs on the student sign-in screen.
  document.querySelectorAll('[data-auth-tab]').forEach((button) => {
    button.addEventListener('click', () => {
      const name = button.dataset.authTab;
      document.querySelectorAll('[data-auth-tab]').forEach((tab) => {
        const active = tab === button;
        tab.classList.toggle('active', active);
        tab.setAttribute('aria-selected', String(active));
      });
      document.querySelectorAll('[data-auth-panel]').forEach((panel) => {
        const active = panel.dataset.authPanel === name;
        panel.hidden = !active;
        panel.classList.toggle('hidden', !active);
      });
    });
  });

  if (page === 'student' && body.dataset.authenticated === 'true') initStudent();
  if (page === 'doctor' && body.dataset.authenticated === 'true') initDoctor();

  // Sends one check-in to the server (replaces the old Socket.IO event).
  async function sendCheckIn(data) {
    try {
      return await fetchJson('/api/check-in', { method: 'POST', body: JSON.stringify(data) });
    } catch (error) {
      return { ok: false, message: error.message || 'Could not reach SmartAttend. Try again.' };
    }
  }

  function parsePayload(value) {
    try {
      const data = typeof value === 'string' ? JSON.parse(value) : value;
      if (!data || typeof data !== 'object') return null;
      const lectureId = Number(data.l);
      if (data.v !== 1 || !Number.isInteger(lectureId) || lectureId < 1 || !Number.isInteger(data.s) || typeof data.t !== 'string') return null;
      return { v: 1, l: lectureId, s: data.s, t: data.t };
    } catch (_error) {
      return null;
    }
  }

  function initStudent() {
    let scanner = null;
    let scannerRunning = false;
    let submitting = false;
    let activeLectureTimer = null;

    function showCheckInResult(result) {
      const success = Boolean(result?.ok);
      setScanResult(result?.message || 'Attendance update received.', success ? 'success' : 'error');
      showToast(result?.message || 'Attendance update received.', success ? 'success' : 'error');
      if (success) {
        document.getElementById('checkin-code-input').value = '';
        notifyStudent(result.message);
      }
      submitting = false;
    }

    function setScanResult(message, state = '') {
      const result = document.getElementById('scan-result');
      if (!result) return;
      result.classList.remove('success', 'error');
      if (state) result.classList.add(state);
      const text = result.querySelector('span:last-child');
      if (text) text.textContent = message;
    }

    function stopScanner() {
      if (!scanner || !scannerRunning) return;
      scannerRunning = false;
      const card = document.querySelector('.student-qr-fallback');
      scanner.stop().catch(() => {}).finally(() => {
        scanner.clear().catch(() => {});
        card?.classList.remove('scanner-active');
        scanner = null;
      });
    }

    function submitPayload(rawPayload, method) {
      const payload = parsePayload(rawPayload);
      if (!payload) {
        setScanResult('This does not look like a SmartAttend lecture code.', 'error');
        return false;
      }
      if (submitting) return true;
      submitting = true;
      setScanResult('Checking your attendance…');
      sendCheckIn({ payload, method }).then(showCheckInResult);
      return true;
    }

    async function loadActiveLectures() {
      const select = document.getElementById('active-lecture-select');
      try {
        const current = select.value;
        const result = await fetchJson('/api/active-lectures');
        const lectures = result.lectures || [];
        select.innerHTML = lectures.length
          ? '<option value="">Choose a lecture…</option>' + lectures.map((lecture) =>
            `<option value="${Number(lecture.id)}">${escapeHtml(lecture.course_code)} — ${escapeHtml(lecture.title)}</option>`
          ).join('')
          : '<option value="">No active lectures right now</option>';
        if (lectures.some((lecture) => String(lecture.id) === current)) select.value = current;
        select.disabled = lectures.length === 0;
        document.querySelector('#checkin-code-form button[type="submit"]').disabled = lectures.length === 0;
      } catch (_error) {
        select.innerHTML = '<option value="">Could not load active lectures</option>';
        select.disabled = true;
        document.querySelector('#checkin-code-form button[type="submit"]').disabled = true;
      }
    }

    document.getElementById('checkin-code-form')?.addEventListener('submit', (event) => {
      event.preventDefault();
      const lectureId = Number(document.getElementById('active-lecture-select').value);
      const code = document.getElementById('checkin-code-input').value.replace(/\s/g, '');
      if (!Number.isInteger(lectureId) || lectureId < 1 || !/^\d{6}$/.test(code)) {
        setScanResult('Choose a lecture and enter all six digits.', 'error');
        return;
      }
      if (submitting) return;
      submitting = true;
      setScanResult('Checking your attendance…');
      sendCheckIn({ method: 'code', lecture_id: lectureId, code }).then(showCheckInResult);
    });

    document.getElementById('start-qr')?.addEventListener('click', async () => {
      if (!window.isSecureContext) {
        setScanResult('Camera access requires HTTPS or localhost.', 'error');
        return;
      }
      if (typeof window.Html5Qrcode !== 'function') {
        setScanResult('The camera scanner library did not load. Refresh and try again.', 'error');
        return;
      }
      if (scannerRunning) {
        stopScanner();
        setScanResult('Camera scanner closed.');
        return;
      }
      try {
        submitting = false;
        scanner = new window.Html5Qrcode('reader', { verbose: false });
        await scanner.start(
          { facingMode: 'environment' },
          { fps: 10, qrbox: { width: 230, height: 230 }, aspectRatio: 1 },
          (decodedText) => {
            const accepted = submitPayload(decodedText, 'qr');
            if (accepted) stopScanner();
          },
          () => {}
        );
        scannerRunning = true;
        document.querySelector('.student-qr-fallback')?.classList.add('scanner-active');
        setScanResult('Camera is on. Point it at the current lecture QR code.');
      } catch (error) {
        scanner = null;
        setScanResult(error?.message || 'Could not open the camera. Check browser permissions.', 'error');
      }
    });

    document.getElementById('enable-notifications')?.addEventListener('click', async (event) => {
      if (!('Notification' in window)) {
        showToast('Browser notifications are not supported here.', 'error');
        return;
      }
      const permission = Notification.permission === 'default' ? await Notification.requestPermission() : Notification.permission;
      if (permission === 'granted') {
        event.currentTarget.textContent = 'Notifications enabled';
        showToast('You will receive a browser notification after check-in.');
      } else {
        showToast('Notifications are blocked in your browser settings.', 'error');
      }
    });

    function notifyStudent(message) {
      if ('Notification' in window && Notification.permission === 'granted') {
        try { new Notification('SmartAttend check-in', { body: message, tag: 'smartattend-checkin' }); } catch (_error) { /* Tab toast remains available. */ }
      }
    }

    loadActiveLectures();
    activeLectureTimer = window.setInterval(loadActiveLectures, 15000);
    window.addEventListener('pagehide', () => {
      if (activeLectureTimer) window.clearInterval(activeLectureTimer);
      stopScanner();
    });
  }

  function initDoctor() {
    let lectures = [];
    let selectedLectureId = null;
    let selectedLecture = null;
    let lastPayload = '';
    let qrRefreshTimer = null;
    let codeRefreshTimer = null;
    let countdownTimer = null;
    let refreshingQr = false;
    let audioContext = null;
    const codeRotationSeconds = Math.max(1, Number(body.dataset.codeRotation || 10));
    let codeSecondsRemaining = codeRotationSeconds;
    const qrRotationMilliseconds = Math.max(1000, Number(body.dataset.qrRotation || 3) * 1000);

    // Every 3 seconds: refresh the lecture list and the open roster.
    // If more students are present than last time, play the alert.
    let lastPresent = null;
    let pollTimer = null;

    async function pollDoctor() {
      try {
        await loadLectures(false);
        if (selectedLectureId) await loadSelectedRoster(true);
        setConnection(true);
        const present = selectedLecture ? Number(selectedLecture.present_count || 0) : null;
        if (lastPresent !== null && present !== null && present > lastPresent) {
          playAttendanceAlert();
          if ('Notification' in window && Notification.permission === 'granted') {
            try { new Notification('SmartAttend', { body: 'A student checked in.' }); } catch (_error) { /* The roster is the primary notification. */ }
          }
        }
        lastPresent = present;
      } catch (_error) {
        setConnection(false);
      }
    }

    function formatLocalTime(isoString) {
      if (!isoString) return '—';
      const date = new Date(isoString);
      return Number.isNaN(date.getTime()) ? '—' : date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    }

    function renderLectureList() {
      const list = document.getElementById('lecture-list');
      const count = document.getElementById('lecture-count');
      count.textContent = String(lectures.length);
      if (!lectures.length) {
        list.innerHTML = '<div class="empty-state small-empty">Your sessions will appear here.</div>';
        return;
      }
      list.innerHTML = lectures.map((lecture) => {
        const active = lecture.status === 'active';
        const selected = Number(lecture.id) === Number(selectedLectureId);
        return `<button type="button" class="lecture-item${active ? ' active-lecture' : ''}${selected ? ' selected' : ''}" data-lecture-id="${Number(lecture.id)}">
          <span class="lecture-item-icon" aria-hidden="true">${active ? '◉' : '◷'}</span>
          <span class="lecture-item-copy"><strong>${escapeHtml(lecture.title)}</strong><small>${escapeHtml(lecture.course_code)} · ${escapeHtml(lecture.started_by || 'Staff')} · ${formatLocalTime(lecture.started_at)}</small></span>
          <span class="lecture-item-status${active ? ' is-active' : ''}">${active ? 'LIVE' : 'ENDED'}</span>
        </button>`;
      }).join('');
      list.querySelectorAll('[data-lecture-id]').forEach((button) => {
        button.addEventListener('click', () => selectLecture(Number(button.dataset.lectureId)));
      });
    }

    function updateSelectedHeader() {
      const title = document.getElementById('selected-lecture-title');
      const subtitle = document.getElementById('selected-lecture-subtitle');
      const badge = document.getElementById('lecture-status');
      const closeButton = document.getElementById('close-lecture-button');
      const exportButton = document.getElementById('export-button');
      const presentCodeButton = document.getElementById('present-code');
      if (!selectedLecture) {
        title.textContent = 'Choose a lecture';
        subtitle.textContent = 'Start a session or select one from your list.';
        badge.classList.remove('live');
        badge.innerHTML = '<span class="status-dot"></span><span>NO SESSION</span>';
        closeButton.disabled = true;
        exportButton.disabled = true;
        presentCodeButton.disabled = true;
        return;
      }
      title.textContent = selectedLecture.title;
      subtitle.textContent = `${selectedLecture.course_code} · ${selectedLecture.started_by || 'Staff'} · Started ${formatLocalTime(selectedLecture.started_at)}`;
      const active = selectedLecture.status === 'active';
      const canManage = selectedLecture.can_manage !== false;
      badge.classList.toggle('live', active);
      badge.innerHTML = `<span class="status-dot"></span><span>${active ? 'LIVE SESSION' : 'SESSION ENDED'}</span>`;
      closeButton.disabled = !active || !canManage;
      exportButton.disabled = !canManage;
      presentCodeButton.disabled = !active;
    }

    function updateStats() {
      const lecture = selectedLecture;
      document.getElementById('present-count').textContent = lecture ? String(lecture.present_count || 0) : '0';
      document.getElementById('registered-count').textContent = lecture ? String(lecture.student_count || 0) : '0';
      document.getElementById('roster-summary').textContent = lecture
        ? `${lecture.present_count || 0} of ${lecture.student_count || 0} students checked in`
        : 'Waiting for a session';
      updateCountdown();
    }

    function updateCountdown() {
      const output = document.getElementById('time-remaining');
      if (!selectedLecture || selectedLecture.status !== 'active') {
        output.textContent = selectedLecture ? 'Ended' : '—';
        return;
      }
      const seconds = Math.max(0, Math.floor((new Date(selectedLecture.ends_at).getTime() - Date.now()) / 1000));
      if (seconds <= 0) {
        output.textContent = 'Closing';
        return;
      }
      const hours = Math.floor(seconds / 3600);
      const minutes = Math.floor((seconds % 3600) / 60);
      const remainingSeconds = seconds % 60;
      output.textContent = hours ? `${hours}h ${String(minutes).padStart(2, '0')}m` : `${String(minutes).padStart(2, '0')}:${String(remainingSeconds).padStart(2, '0')}`;
      const codeCountdown = document.getElementById('code-countdown');
      if (codeCountdown) {
        codeCountdown.textContent = String(Math.max(0, codeSecondsRemaining));
        if (codeSecondsRemaining > 0) codeSecondsRemaining -= 1;
      }
    }

    function renderRoster(rows) {
      const table = document.getElementById('attendance-rows');
      if (!rows?.length) {
        table.innerHTML = '<tr><td colspan="5" class="empty-table">No student accounts are registered yet.</td></tr>';
        return;
      }
      table.innerHTML = rows.map((row) => `<tr data-student-id="${escapeHtml(row.student_id)}">
        <td>${escapeHtml(row.student_name)}</td>
        <td class="student-id-cell">${escapeHtml(row.student_id)}</td>
        <td><span class="attendance-status${row.status === 'Present' ? ' present' : ''}"><i></i>${escapeHtml(row.status)}</span></td>
        <td>${row.checked_at ? formatLocalTime(row.checked_at) : '—'}</td>
        <td>${row.method ? escapeHtml(row.method.toUpperCase()) : '—'}</td>
      </tr>`).join('');
    }

    async function loadSelectedRoster(quiet = false) {
      if (!selectedLectureId) return;
      try {
        const result = await fetchJson(`/api/lectures/${selectedLectureId}/attendance`);
        selectedLecture = { ...selectedLecture, ...result.lecture };
        renderRoster(result.attendance);
        renderLectureList();
        updateSelectedHeader();
        updateStats();
      } catch (error) {
        if (!quiet) showToast(error.message, 'error');
      }
    }

    function stopQrRefresh() {
      if (qrRefreshTimer) window.clearTimeout(qrRefreshTimer);
      qrRefreshTimer = null;
      lastPayload = '';
    }

    function scheduleQrRefresh(delay) {
      if (!document.getElementById('doctor-qr-fallback')?.open) return;
      if (qrRefreshTimer) window.clearTimeout(qrRefreshTimer);
      qrRefreshTimer = window.setTimeout(refreshQr, delay);
    }

    function stopCodeRefresh() {
      if (codeRefreshTimer) window.clearTimeout(codeRefreshTimer);
      codeRefreshTimer = null;
    }

    async function refreshCheckinCode() {
      if (!selectedLecture || selectedLecture.status !== 'active') return;
      try {
        const result = await fetchJson(`/api/lectures/${selectedLectureId}/checkin-code`);
        document.getElementById('checkin-code').textContent = result.code;
        codeSecondsRemaining = result.seconds_remaining;
        document.getElementById('code-countdown').textContent = String(codeSecondsRemaining);
        stopCodeRefresh();
        codeRefreshTimer = window.setTimeout(
          refreshCheckinCode,
          Math.max(1, codeSecondsRemaining) * 1000 + 120
        );
      } catch (error) {
        if (error.status === 410) {
          selectedLecture.status = 'ended';
          updateSelectedHeader();
          document.getElementById('checkin-code').textContent = '------';
          stopCodeRefresh();
        } else if (error.status !== 401) {
          console.warn('Could not refresh the lecture code:', error.message);
          stopCodeRefresh();
          codeRefreshTimer = window.setTimeout(refreshCheckinCode, 3000);
        }
      }
    }

    async function refreshQr() {
      if (!selectedLecture || selectedLecture.status !== 'active') return;
      if (!document.getElementById('doctor-qr-fallback')?.open) return;
      if (refreshingQr) {
        scheduleQrRefresh(250);
        return;
      }
      refreshingQr = true;
      try {
        const result = await fetchJson(`/api/lectures/${selectedLectureId}/qr`);
        const payloadText = JSON.stringify(result.payload);
        if (payloadText !== lastPayload) {
          lastPayload = payloadText;
          const image = document.getElementById('qr-image');
          image.src = result.image_data;
          image.hidden = false;
          document.getElementById('qr-placeholder').hidden = true;
          document.getElementById('qr-caption-text').textContent = `Rotates every ${qrRotationMilliseconds / 1000} seconds`;
        }
        scheduleQrRefresh(Math.max(250, Number(result.seconds_remaining) * 1000 + 100));
      } catch (error) {
        if (error.status === 410) {
          selectedLecture.status = 'ended';
          updateSelectedHeader();
          stopQrRefresh();
          document.getElementById('qr-placeholder').hidden = false;
          document.getElementById('qr-image').hidden = true;
          document.getElementById('qr-caption-text').textContent = 'This session has ended';
        } else if (error.status !== 401) {
          console.warn('Could not refresh the rotating QR code:', error.message);
          scheduleQrRefresh(1500);
        }
      } finally {
        refreshingQr = false;
      }
    }

    document.getElementById('doctor-qr-fallback')?.addEventListener('toggle', (event) => {
      if (event.currentTarget.open && selectedLecture?.status === 'active') {
        refreshQr();
      } else {
        stopQrRefresh();
      }
    });

    async function selectLecture(lectureId) {
      selectedLectureId = lectureId;
      selectedLecture = lectures.find((lecture) => Number(lecture.id) === Number(lectureId)) || null;
      lastPayload = '';
      renderLectureList();
      updateSelectedHeader();
      updateStats();
      document.getElementById('attendance-rows').innerHTML = '<tr><td colspan="5" class="empty-table">Loading roster…</td></tr>';
      document.getElementById('qr-placeholder').hidden = false;
      document.getElementById('qr-image').hidden = true;
      stopQrRefresh();
      stopCodeRefresh();
      document.getElementById('checkin-code').textContent = '------';
      codeSecondsRemaining = codeRotationSeconds;
      if (selectedLecture?.status === 'active') {
        document.getElementById('qr-caption-text').textContent = `Rotates every ${qrRotationMilliseconds / 1000} seconds`;
        refreshCheckinCode();
        if (document.getElementById('doctor-qr-fallback').open) {
          refreshQr();
        }
      } else {
        document.getElementById('qr-caption-text').textContent = 'Select a live session to show its QR code';
      }
      await loadSelectedRoster();
    }

    async function loadLectures(chooseDefault = true) {
      try {
        const result = await fetchJson('/api/lectures');
        lectures = result.lectures || [];
        setConnection(true);
        renderLectureList();
        if (selectedLectureId && lectures.some((lecture) => Number(lecture.id) === Number(selectedLectureId))) {
          selectedLecture = lectures.find((lecture) => Number(lecture.id) === Number(selectedLectureId));
          updateSelectedHeader();
          updateStats();
          if (selectedLecture.status !== 'active') {
            stopQrRefresh();
            stopCodeRefresh();
            document.getElementById('checkin-code').textContent = '------';
          }
          return;
        }
        if (chooseDefault && lectures.length) {
          const initial = lectures.find((lecture) => lecture.status === 'active') || lectures[0];
          selectLecture(Number(initial.id));
        }
      } catch (error) {
        setConnection(false);
        showToast(error.message || 'Could not load lecture sessions.', 'error');
      }
    }

    function playAttendanceAlert() {
      try {
        const AudioContextClass = window.AudioContext || window.webkitAudioContext;
        if (!AudioContextClass) return;
        audioContext ||= new AudioContextClass();
        if (audioContext.state === 'suspended') audioContext.resume();
        const now = audioContext.currentTime;
        [880, 1174].forEach((frequency, index) => {
          const oscillator = audioContext.createOscillator();
          const gain = audioContext.createGain();
          oscillator.type = 'sine';
          oscillator.frequency.value = frequency;
          gain.gain.setValueAtTime(0.0001, now + index * 0.11);
          gain.gain.exponentialRampToValueAtTime(0.08, now + index * 0.11 + 0.025);
          gain.gain.exponentialRampToValueAtTime(0.0001, now + index * 0.11 + 0.12);
          oscillator.connect(gain);
          gain.connect(audioContext.destination);
          oscillator.start(now + index * 0.11);
          oscillator.stop(now + index * 0.11 + 0.13);
        });
      } catch (_error) { /* Live roster updates still work when audio is unavailable. */ }
    }

    document.getElementById('create-lecture-form')?.addEventListener('submit', async (event) => {
      event.preventDefault();
      const form = event.currentTarget;
      const submit = form.querySelector('[type="submit"]');
      try {
        const AudioContextClass = window.AudioContext || window.webkitAudioContext;
        if (AudioContextClass && !audioContext) audioContext = new AudioContextClass();
        if (audioContext?.state === 'suspended') audioContext.resume();
      } catch (_error) { /* Audio alerts are optional. */ }
      submit.disabled = true;
      const fields = new FormData(form);
      try {
        const result = await fetchJson('/api/lectures', {
          method: 'POST',
          body: JSON.stringify({
            title: fields.get('title'),
            course_code: fields.get('course_code'),
            duration_minutes: Number(fields.get('duration_minutes'))
          })
        });
        form.reset();
        form.elements.duration_minutes.value = '60';
        await loadLectures(false);
        await selectLecture(Number(result.lecture.id));
        showToast('Lecture session is live.');
      } catch (error) {
        showToast(error.message || 'Could not start the lecture.', 'error');
      } finally {
        submit.disabled = false;
      }
    });

    document.getElementById('close-lecture-button')?.addEventListener('click', async () => {
      if (!selectedLectureId || !window.confirm('End check-in for this lecture now?')) return;
      try {
        const result = await fetchJson(`/api/lectures/${selectedLectureId}/close`, { method: 'POST' });
        selectedLecture = result.lecture;
        await loadLectures(false);
        updateSelectedHeader();
        updateStats();
        stopQrRefresh();
        stopCodeRefresh();
        document.getElementById('checkin-code').textContent = '------';
        document.getElementById('qr-placeholder').hidden = false;
        document.getElementById('qr-image').hidden = true;
        document.getElementById('qr-caption-text').textContent = 'This session has ended';
        showToast('Lecture session ended.');
      } catch (error) {
        showToast(error.message || 'Could not end the lecture.', 'error');
      }
    });

    document.getElementById('export-button')?.addEventListener('click', () => {
      if (!selectedLectureId) return;
      window.location.assign(`/api/lectures/${selectedLectureId}/export.xlsx`);
    });

    const qrDisplay = document.querySelector('.qr-display');
    const presentQrButton = document.getElementById('present-qr');
    const codeDisplay = document.getElementById('checkin-code-display');
    const presentCodeButton = document.getElementById('present-code');

    async function togglePresentation(element, button, idleLabel) {
      if (!element || !button) return;
      if (document.fullscreenElement === element || element.classList.contains('presentation-fallback')) {
        if (document.fullscreenElement === element && document.exitFullscreen) {
          await document.exitFullscreen().catch(() => {});
        } else {
          element.classList.remove('presentation-fallback');
          button.textContent = idleLabel;
        }
        return;
      }
      if (element.requestFullscreen) {
        try { await element.requestFullscreen(); }
        catch (_error) {
          element.classList.add('presentation-fallback');
          button.textContent = 'Exit presentation';
        }
      } else {
        element.classList.add('presentation-fallback');
        button.textContent = 'Exit presentation';
      }
    }

    presentQrButton?.addEventListener('click', () => togglePresentation(qrDisplay, presentQrButton, 'Full screen QR'));
    presentCodeButton?.addEventListener('click', () => togglePresentation(codeDisplay, presentCodeButton, 'Display code'));
    document.addEventListener('fullscreenchange', () => {
      if (presentQrButton) presentQrButton.textContent = document.fullscreenElement === qrDisplay ? 'Exit presentation' : 'Full screen QR';
      if (presentCodeButton) presentCodeButton.textContent = document.fullscreenElement === codeDisplay ? 'Exit presentation' : 'Display code';
    });

    document.getElementById('enable-doctor-notifications')?.addEventListener('click', async (event) => {
      if (!('Notification' in window)) {
        showToast('Browser notifications are not supported here.', 'error');
        return;
      }
      const permission = Notification.permission === 'default' ? await Notification.requestPermission() : Notification.permission;
      if (permission === 'granted') {
        event.currentTarget.textContent = 'Alerts enabled';
        showToast('You will be notified when students check in.');
      } else {
        showToast('Notifications are blocked in your browser settings. Sound alerts remain available.', 'error');
      }
    });

    loadLectures();
    pollTimer = window.setInterval(pollDoctor, 3000);
    countdownTimer = window.setInterval(updateCountdown, 1000);
    window.addEventListener('pagehide', () => {
      stopQrRefresh();
      stopCodeRefresh();
      if (countdownTimer) window.clearInterval(countdownTimer);
      if (pollTimer) window.clearInterval(pollTimer);
      if (audioContext?.state !== 'closed') audioContext?.close();
    });
  }

  // Forms marked data-confirm ask before they submit (delete, reset).
  document.addEventListener('submit', (event) => {
    const message = event.target?.dataset?.confirm;
    if (message && !window.confirm(message)) event.preventDefault();
  });
})();
