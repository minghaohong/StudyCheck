
    const video = document.getElementById('video');
    const statusBox = document.getElementById('status');
    // 在线模式共享状态（供 tick / beforeunload 访问；具体赋值在 onlineMode 块内）
    let onlineShared = { opened: false, refresh: null };
    const homeworkForm = document.getElementById('homeworkForm');
    const hasHomeworkFields = true;
    const homeworkStatus = document.getElementById('homeworkStatus');
    const draftBadge = document.getElementById('draftBadge');
    const clearDraftButton = document.getElementById('clearDraftButton');
    const goSelfCheckButton = document.getElementById('goSelfCheckButton');
    const questionJump = document.getElementById('questionJump');
    const saveToast = document.getElementById('saveToast');
    const scriptError = document.getElementById('scriptError');
    const watchMeterBar = document.getElementById('watchMeterBar');
    const watchPercent = document.getElementById('watchPercent');
    const watchMarker = document.getElementById('watchMarker');
    let lastWatchPercent = 0;
    function positionWatchMarker(percent) {
      lastWatchPercent = Number.isFinite(percent) ? percent : 0;
      if (!watchMarker) return;
      const meter = watchMarker.parentElement
        ? watchMarker.parentElement.querySelector('.watch-meter')
        : null;
      const width = meter ? meter.clientWidth : 0;
      const half = 12;
      const usable = Math.max(1, width - half * 2);
      const ratio = Math.max(0, Math.min(100, lastWatchPercent)) / 100;
      const cx = half + usable * ratio;
      watchMarker.style.left = `${cx.toFixed(1)}px`;
      const watchCat = watchMarker.querySelector('.cat-wrap');
      if (watchCat) {
        // 猫在球左后方（右偏移 24 + 宽 47），靠左时淡出，避免跑出卡片
        watchCat.style.opacity = String(Math.max(0, Math.min(1, (cx - 71) / 26)));
      }
    }
    function setWatchMeterPercent(percent) {
      const value = Math.max(0, Math.min(100, Math.round(Number(percent) || 0)));
      if (watchMeterBar) {
        watchMeterBar.style.width = `${value}%`;
      }
      positionWatchMarker(value);
    }
    window.addEventListener('resize', () => positionWatchMarker(lastWatchPercent));
    const sessionId = 'isolated-test';
    const draftKey = 'isolated-playback-test';
    const initialWatchedSeconds = 0;
    const initialLastPositionSeconds = 0;
    const initialCompleted = false;
    const onlineMode = false;
    const needsDownload = false;
    const onlineUrl = "";
    let learningSessionExpiresAt = null;
    let learningSessionDurationSeconds = 0;
    const declaredDuration = Number(0) || 0;
    let teacherWindowGranted = false;
    let grantNeedsActivation = false;
    let pendingGrantSeconds = Number(0) || 0;
    let grantPickupExpiresAt = Number(0) || 0;
    let windowLockState = null;
    const windowReopenable = false;
    const resubmitPanel = document.getElementById('resubmitPanel');
    const resubmitButton = document.getElementById('resubmitButton');
    const resubmitActivateButton = document.getElementById('resubmitActivateButton');
    const resubmitPickupHint = document.getElementById('resubmitPickupHint');
    const resubmitReason = document.getElementById('resubmitReason');
    const resubmitMinutes = document.getElementById('resubmitMinutes');
    if (resubmitMinutes && learningSessionDurationSeconds) resubmitMinutes.value = String(Math.max(5, Math.min(180, Math.round(Number(learningSessionDurationSeconds) / 60))));
    const resubmitStatus = document.getElementById('resubmitStatus');
    let resubmitPollTimer = null;
    const maxAttachmentBytes = 20 * 1024 * 1024;
    const maxWatchCreditSeconds = 30;
    const seekJumpToleranceSeconds = 2.5;
    // 观看证据上报节流：30 秒一次，且累计秒数至少涨 5 秒才发。
    // 两次都写进常量，避免以后又在两个地方各写一个魔法数字。
    const REPORT_INTERVAL_SECONDS = 30;
    const REPORT_MIN_GROWTH_SECONDS = 5;
    let sessionWatched = 0;
    let lastTime = 0;
    let lastTick = 0;
    // 之前的窗口只剩「上一个自然日」那一条时，重看本视频可以重新开今天的窗口，
    // 所以这里不能因为「以前完成过」就跳过核验上报——否则学生隔天回来永远解不开。
    let sent = initialCompleted && !windowReopenable;
    let lastReport = 0;
    // 上一次成功上报时的「累计有效观看秒数」，用于「没涨够就不发」的增量门槛。
    let lastReportWatched = initialWatchedSeconds;
    let completeError = '';
    let completeRetryAt = 0;
    let draftTimer = null;
    let draftDirty = false;
    let toastTimer = null;
    function refreshLearningSession() {
      const node = document.getElementById('learningSession');
      if (!node) return;
      const hasWindow = Boolean(learningSessionExpiresAt && learningSessionDurationSeconds);
      // v2 待领取：还没有起止时间，但页面必须给「开始补时」，不能静默什么都不显示。
      if (!hasWindow && !grantNeedsActivation) return;
      const remaining = hasWindow
        ? Math.max(0, Math.ceil(Number(learningSessionExpiresAt) - Date.now() / 1000))
        : 0;
      const minutes = Math.floor(remaining / 60);
      const seconds = remaining % 60;
      node.hidden = false;
      if (grantNeedsActivation) {
        node.textContent = '老师已批准补时，点下方「开始补时」后才开始计时。';
      } else if (remaining > 0) {
        node.textContent = `${teacherWindowGranted ? '老师已放行，补交' : '本视频作答'}剩余：${minutes}分${String(seconds).padStart(2, '0')}秒`;
      } else {
        node.textContent = '本视频的作答窗口已结束，答案已冻结（不能再改）；已保存的内容仍可正常提交自查。';
      }
      if (resubmitPanel) resubmitPanel.hidden = (remaining > 0 && !grantNeedsActivation) || !hasHomeworkFields;
      const resubmitTextNode = document.getElementById('resubmitText');
      if (resubmitTextNode && remaining <= 0) {
        resubmitTextNode.textContent = grantNeedsActivation
          ? '老师已经批准这次补时。点「开始补时」后窗口才开始计时，计时期间可修改并保存答案。'
          : '本次作答窗口已结束：已保存的答案仍可提交自查；需要补写请点下方「申请老师放行」，批准后本页会自动刷新。';
      }
      if (resubmitButton) resubmitButton.hidden = Boolean(grantNeedsActivation);
      if (resubmitActivateButton) {
        resubmitActivateButton.hidden = !grantNeedsActivation;
        if (grantNeedsActivation) {
          const label = pendingGrantSeconds > 0 ? `开始补时（${Math.round(pendingGrantSeconds / 60)} 分钟）` : '开始补时';
          resubmitActivateButton.textContent = label;
        }
      }
      if (resubmitPickupHint) {
        resubmitPickupHint.hidden = !grantNeedsActivation || !grantPickupExpiresAt;
        if (!resubmitPickupHint.hidden) {
          const deadline = new Date(grantPickupExpiresAt * 1000);
          const pad = (value) => String(value).padStart(2, '0');
          resubmitPickupHint.textContent = `领取期限：${deadline.getFullYear()}-${pad(deadline.getMonth() + 1)}-${pad(deadline.getDate())} ${pad(deadline.getHours())}:${pad(deadline.getMinutes())} 前开始仍有效，过期需重新申请。`;
        }
      }
      // 这个函数每秒跑一次，全量改写 disabled 会让播放页持续掉帧；
      // 只在「锁定/解锁」真正翻转时才动 DOM。
      const windowOpen = remaining > 0;
      if (windowLockState !== windowOpen) {
        windowLockState = windowOpen;
        homeworkForm.querySelectorAll('textarea[data-key], input.attachment-input').forEach((field) => { field.disabled = !windowOpen; });
        homeworkForm.querySelectorAll('.attachment-delete').forEach((button) => { button.disabled = !windowOpen; });
        const saveButton = document.querySelector('button[form="homeworkForm"]');
        if (saveButton) saveButton.disabled = !windowOpen;
        if (clearDraftButton) clearDraftButton.disabled = !windowOpen;
      }
    }
    async function pollResubmit(options) {
      const silent = Boolean(options && options.silent);
      if (!resubmitPanel || resubmitPanel.hidden) return;
      try {
        const response = await fetch('', { method:'POST', headers:{'Content-Type':'application/json'}, body:'{}' });
        const data = await readJsonResponse(response);
        if (!response.ok || !data.ok) throw new Error(data.error || '查询失败');
        const request = data.request || {};
        const windowState = data.answer_window || {};
        if (request.status === 'approved' && request.needs_activation) {
          // 老师批了但计时还没开始：给「开始补时」按钮，不假装已放行。
          grantNeedsActivation = true;
          pendingGrantSeconds = Number(request.window_seconds) || pendingGrantSeconds;
          grantPickupExpiresAt = Number(request.grant_pickup_expires_at) || grantPickupExpiresAt;
          resubmitStatus.textContent = '老师已批准补时，点「开始补时」后开始计时。';
          resubmitButton.disabled = false;
          refreshLearningSession();
        } else if (request.status === 'approved' && (request.grant_state === 'expired' || request.pickup_expired)) {
          grantNeedsActivation = false;
          resubmitStatus.textContent = '这次补时的领取期限已过，需要重新申请。';
          resubmitButton.disabled = false;
          refreshLearningSession();
        } else if (request.status === 'approved' && windowState.granted) {
          grantNeedsActivation = false;
          learningSessionExpiresAt = Number(windowState.expires_at);
          learningSessionDurationSeconds = Number(windowState.duration_seconds);
          teacherWindowGranted = true;
          resubmitStatus.textContent = '老师已批准，新的作答窗口已开启。';
          if (resubmitPollTimer) { clearInterval(resubmitPollTimer); resubmitPollTimer = null; }
          refreshLearningSession();
        } else if (request.status === 'approved') {
          // 云端批了但本地没拿到有效放行窗口：不能静默干等，也不能假装已开启。
          resubmitStatus.textContent = '老师已批准，正在同步放行时间；若超过 1 分钟仍未解锁，请关闭本页后重新打开该视频。';
          resubmitButton.disabled = true;
          if (!resubmitPollTimer) resubmitPollTimer = setInterval(() => pollResubmit({ silent: true }), 5000);
        } else if (request.status === 'rejected') {
          resubmitStatus.textContent = '老师已拒绝：' + (request.teacher_note || '未填写说明') + '。可重新申请。';
          resubmitButton.disabled = false;
          if (resubmitPollTimer) { clearInterval(resubmitPollTimer); resubmitPollTimer = null; }
        } else if (request.status === 'pending') {
          resubmitStatus.textContent = '已发送申请，等待老师审批。';
          resubmitButton.disabled = true;
          if (!resubmitPollTimer) resubmitPollTimer = setInterval(() => pollResubmit({ silent: true }), 5000);
        }
      } catch (error) {
        if (!silent) resubmitStatus.textContent = error.message || '暂时无法查询审批状态，未获得批准前不会解锁。';
      }
    }
    if (resubmitButton) resubmitButton.addEventListener('click', async () => {
      const requestedMinutes = Number(resubmitMinutes.value);
      if (!Number.isInteger(requestedMinutes) || requestedMinutes < 5 || requestedMinutes > 180) {
        resubmitStatus.textContent = '申请时长请输入 5 到 180 分钟的整数。';
        return;
      }
      resubmitButton.disabled = true;
      resubmitStatus.textContent = '正在发送申请…';
      try {
        const response = await fetch('', {
          method:'POST', headers:{'Content-Type':'application/json'},
          body:JSON.stringify({reason:resubmitReason.value || '', requested_minutes:requestedMinutes})
        });
        const data = await readJsonResponse(response);
        if (!response.ok || !data.ok) throw new Error(data.error || '申请失败');
        if (data.request && data.request.status === 'approved' && data.request.needs_activation) {
          grantNeedsActivation = true;
          pendingGrantSeconds = Number(data.request.window_seconds) || pendingGrantSeconds;
          grantPickupExpiresAt = Number(data.request.grant_pickup_expires_at) || grantPickupExpiresAt;
          resubmitButton.disabled = false;
          resubmitStatus.textContent = '已批准，点「开始补时」后开始计时。';
          refreshLearningSession();
        } else if (data.request && data.request.status === 'approved' && data.answer_window && data.answer_window.granted) {
          grantNeedsActivation = false;
          learningSessionExpiresAt = Number(data.answer_window.expires_at);
          learningSessionDurationSeconds = Number(data.answer_window.duration_seconds);
          teacherWindowGranted = true;
          resubmitStatus.textContent = '申请已批准，作答窗口已开启。';
          refreshLearningSession();
        } else if (data.request && data.request.status === 'approved') {
          resubmitStatus.textContent = '老师已批准，正在同步放行时间…';
          if (!resubmitPollTimer) resubmitPollTimer = setInterval(() => pollResubmit({ silent: true }), 5000);
        } else {
          resubmitStatus.textContent = '申请已送达老师，等待审批。';
          if (!resubmitPollTimer) resubmitPollTimer = setInterval(() => pollResubmit({ silent: true }), 5000);
        }
      } catch (error) {
        resubmitStatus.textContent = error.message || '申请失败；未获批准前不会解锁。';
        resubmitButton.disabled = false;
      }
    });
    if (resubmitActivateButton) resubmitActivateButton.addEventListener('click', async () => {
      resubmitActivateButton.disabled = true;
      resubmitStatus.textContent = '正在开始补时…';
      try {
        const response = await fetch('', { method:'POST', headers:{'Content-Type':'application/json'}, body:'{}' });
        const data = await readJsonResponse(response);
        if (!response.ok || !data.ok) throw new Error(data.error || '开始补时失败');
        const windowState = data.answer_window || {};
        if (!windowState.granted) throw new Error('补时尚未生效，请稍后重试。');
        grantNeedsActivation = false;
        teacherWindowGranted = true;
        learningSessionExpiresAt = Number(windowState.expires_at);
        learningSessionDurationSeconds = Number(windowState.duration_seconds);
        resubmitStatus.textContent = '补时已开始，计时中。';
        if (resubmitPollTimer) { clearInterval(resubmitPollTimer); resubmitPollTimer = null; }
        refreshLearningSession();
        showToast('补时已开始，可以继续修改答案。');
      } catch (error) {
        resubmitStatus.textContent = error.message || '开始补时失败，请稍后重试。';
        resubmitActivateButton.disabled = false;
      }
    });
    // 学生上次申请后关掉了页面：重新打开或切回前台时主动同步一次审批结果，
    // 不需要退出去再点进来，也不用再重复提交一次申请。
    async function resumeResubmitWatch() {
      if (!resubmitPanel || resubmitPanel.hidden) {
        if (resubmitPollTimer) { clearInterval(resubmitPollTimer); resubmitPollTimer = null; }
        return;
      }
      await pollResubmit({ silent: true });
      if (resubmitPanel && !resubmitPanel.hidden && !resubmitPollTimer) {
        resubmitPollTimer = setInterval(() => pollResubmit({ silent: true }), 5000);
      }
    }
    document.addEventListener('visibilitychange', () => { if (!document.hidden) resumeResubmitWatch(); });
    window.addEventListener('focus', () => { resumeResubmitWatch(); });
    resumeResubmitWatch();
    window.addEventListener('error', (event) => {
      if (!scriptError) {
        return;
      }
      scriptError.hidden = false;
      scriptError.textContent = `播放器脚本异常：${event.message || '未知错误'}。请关闭本页，回软件重新打开视频。`;
    });
    function setDraftState(text, kind) {
      draftBadge.textContent = text;
      draftBadge.className = `draft-badge ${kind || 'neutral'}`;
    }
    function showToast(text) {
      if (!saveToast) {
        return;
      }
      saveToast.textContent = text;
      saveToast.classList.add('show');
      if (toastTimer) {
        clearTimeout(toastTimer);
      }
      toastTimer = setTimeout(() => {
        saveToast.classList.remove('show');
      }, 5200);
    }
    function filledCount(payload) {
      return Object.values(payload).filter((value) => String(value || '').trim()).length;
    }
    function formatBytes(size) {
      const value = Number(size || 0);
      if (!Number.isFinite(value) || value <= 0) {
        return '';
      }
      if (value < 1024) {
        return `${value} bytes`;
      }
      if (value < 1024 * 1024) {
        return `${(value / 1024).toFixed(1)} KB`;
      }
      return `${(value / 1024 / 1024).toFixed(1)} MB`;
    }
    function attachmentStatus(fieldKey) {
      return homeworkForm.querySelector(`.attachment-status[data-field-key="${CSS.escape(fieldKey)}"]`);
    }
    function attachmentList(fieldKey) {
      return homeworkForm.querySelector(`.attachment-list[data-field-key="${CSS.escape(fieldKey)}"]`);
    }
    function setAttachmentStatus(fieldKey, text, kind) {
      const node = attachmentStatus(fieldKey);
      if (!node) {
        return;
      }
      node.textContent = text || '';
      node.className = `attachment-status ${kind || ''}`;
    }
    function appendAttachmentItem(fieldKey, entry) {
      const list = attachmentList(fieldKey);
      if (!list || !entry) {
        return;
      }
      const item = document.createElement('li');
      item.className = 'attachment-item';
      item.dataset.savedPath = entry.saved_path || '';
      const label = document.createElement('span');
      const sizeText = formatBytes(entry.size);
      label.textContent = `${entry.file_name || entry.saved_name || '未命名附件'}${sizeText ? ` · ${sizeText}` : ''}`;
      const button = document.createElement('button');
      button.className = 'attachment-delete';
      button.type = 'button';
      button.dataset.fieldKey = fieldKey;
      button.dataset.savedPath = entry.saved_path || '';
      button.textContent = '删除';
      item.append(label, button);
      list.appendChild(item);
    }
    async function uploadAttachment(fieldKey, file) {
      if (file.size > maxAttachmentBytes) {
        throw new Error(`${file.name} 超过 20MB，请压缩后再上传。`);
      }
      const form = new FormData();
      form.append('field_key', fieldKey);
      form.append('file', file, file.name);
      const response = await fetch('/mock', {
        method: 'POST',
        body: form
      });
      const data = await readJsonResponse(response);
      if (!response.ok || !data.ok) {
        throw new Error(data.error || '附件上传失败');
      }
      appendAttachmentItem(fieldKey, data.attachment);
      return data;
    }
    async function deleteAttachment(fieldKey, savedPath, button) {
      const response = await fetch('/mock', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ field_key: fieldKey, saved_path: savedPath })
      });
      const data = await readJsonResponse(response);
      if (!response.ok || !data.ok) {
        throw new Error(data.error || '附件删除失败');
      }
      const item = button ? button.closest('.attachment-item') : null;
      if (item) {
        item.remove();
      }
      return data;
    }
    function collectHomeworkPayload() {
      const payload = {};
      homeworkForm.querySelectorAll('textarea[data-key]').forEach((textarea) => {
        payload[textarea.dataset.key] = textarea.value.trim();
      });
      return payload;
    }
    async function readJsonResponse(response) {
      const text = await response.text();
      if (!text) {
        return {};
      }
      try {
        return JSON.parse(text);
      } catch (error) {
        return { ok: false, error: '软件返回内容异常，请回到软件重新打开视频。' };
      }
    }
    function saveDraft() {
      try {
        const draft = {
          saved_at: new Date().toISOString(),
          values: collectHomeworkPayload()
        };
        localStorage.setItem(draftKey, JSON.stringify(draft));
        draftDirty = false;
        setDraftState('草稿已保存', 'ok');
      } catch (error) {
        setDraftState('草稿保存失败', 'warn');
      }
    }
    function scheduleDraftSave() {
      if (draftTimer) {
        clearTimeout(draftTimer);
      }
      draftDirty = true;
      setDraftState('正在保存草稿...', 'warn');
      draftTimer = setTimeout(saveDraft, 350);
    }
    function restoreDraft() {
      try {
        const raw = localStorage.getItem(draftKey);
        if (!raw) {
          return false;
        }
        const parsed = JSON.parse(raw);
        const values = parsed && typeof parsed === 'object' && parsed.values && typeof parsed.values === 'object' ? parsed.values : null;
        if (!values) {
          return false;
        }
        let restored = false;
        homeworkForm.querySelectorAll('textarea[data-key]').forEach((textarea) => {
          const key = textarea.dataset.key;
          const savedValue = typeof values[key] === 'string' ? values[key] : '';
          if (savedValue) {
            textarea.value = savedValue;
            restored = true;
          }
        });
        if (restored) {
          setDraftState('已恢复本地草稿', 'ok');
        }
        return restored;
      } catch (error) {
        setDraftState('草稿读取失败', 'warn');
        return false;
      }
    }
    function clearDraft() {
      try {
        localStorage.removeItem(draftKey);
      } catch (error) {
        // ignore
      }
      draftDirty = false;
      setDraftState('草稿已清除', 'neutral');
    }
    function markSavedDraftSynced() {
      try {
        localStorage.removeItem(draftKey);
      } catch (error) {
        // ignore
      }
      draftDirty = false;
      setDraftState('作业已保存', 'ok');
    }
    if (questionJump) {
      questionJump.addEventListener('click', (event) => {
        const button = event.target.closest('button[data-target]');
        if (!button) {
          return;
        }
        const target = document.getElementById(button.dataset.target || '');
        if (!target) {
          return;
        }
        target.scrollIntoView({ behavior: 'smooth', block: 'center' });
        target.focus();
      });
    }
    function evidencePayload(eventName) {
      const duration = Number.isFinite(video.duration) ? video.duration : 0;
      // 卡顿、解码错误和系统播放器打开时，网页不能证明视频正在播放。
      // 发送 pause，避免服务端墙钟在画面停住时仍累计为有效观看。
      const playbackUnavailable = degradedPlayback &&
        (video.paused || video.readyState < 3 || Boolean(video.error));
      return {
        event: playbackUnavailable ? 'pause' : eventName,
        session_id: sessionId,
        duration_seconds: duration,
        watched_seconds: sessionWatched,
        position_seconds: video.currentTime || 0,
        degraded_playback: degradedPlayback
      };
    }
    function clampRatio(value) {
      if (!Number.isFinite(value)) {
        return 0;
      }
      return Math.max(0, Math.min(1, value));
    }
    function refreshWatchStatus(duration, watchedRatio, positionRatio) {
      if (sent) {
        setWatchMeterPercent(100);
        if (watchPercent) {
          watchPercent.innerHTML = '<strong>有效观看：100%</strong>（已完成），播放位置已达标。';
        }
        statusBox.textContent = '已自动标记完成，可以回到软件查看进度。';
        return;
      }
      const watchedPercent = Math.floor(clampRatio(watchedRatio) * 100);
      const positionPercent = Math.floor(clampRatio(positionRatio) * 100);
      const totalWatched = initialWatchedSeconds + sessionWatched;
      setWatchMeterPercent(watchedPercent);
      if (watchPercent) {
        watchPercent.innerHTML = `<strong>有效观看：${watchedPercent}%</strong>（累计有效播放 ${Math.floor(totalWatched)} 秒），播放位置：${positionPercent}%。`;
      }
      // 自动标记失败后 errorText 会被保留：以前这里每秒把状态栏覆写成进度文案，
      // 于是「已累计有效播放…」和「自动标记失败…」每秒互相覆盖，整个观看过程都在闪。
      if (completeError) {
        return;
      }
      statusBox.textContent = duration > 0
        ? `已累计有效播放 ${Math.floor(totalWatched)} 秒，播放位置 ${positionPercent}%。`
        : '正在读取视频时长。如果长时间不变化，请关闭本页后从软件重新打开视频。';
    }
    function settleWatchCredit(options = {}) {
      const now = Date.now() / 1000;
      const currentTime = video.currentTime || 0;
      if (lastTick) {
        const deltaWall = Math.max(0, now - lastTick);
        const deltaVideo = Math.max(0, currentTime - lastTime);
        const playbackRate = Number.isFinite(video.playbackRate) && video.playbackRate > 0 ? video.playbackRate : 1;
        const maxExpectedVideo = deltaWall * Math.max(1, playbackRate) + seekJumpToleranceSeconds;
        const playbackActive = (options.forceActive === true || !video.paused || video.ended) && !video.seeking;
        if (playbackActive && deltaWall > 0 && deltaVideo > 0 && deltaVideo <= maxExpectedVideo) {
          // 倍速计入「绝对播放时长」：记的是**视频时间轴前进了多少**（deltaVideo），
          // 不再是墙钟 deltaWall。于是 2 倍速看 10 分钟算有效观看 20 分钟，
          // 1.25/1.5 倍按同比例放大，0.5 倍同理按比例缩小。
          //
          // 拖进度条仍然换不到时长：上面的 ``deltaVideo <= maxExpectedVideo``
          // （墙钟 × 倍率 + 跳转容差）已经挡掉了「一秒蹦十分钟」；这一行只是把
          // 校验通过的增量按真实速度记账。
          //
          // 单拍上限也要跟着倍率放大，否则 2 倍速时每拍最多只记 30 秒，
          // 长片会被硬压成半速（学生看完了却显示 50%）。
          const creditCap = maxWatchCreditSeconds * Math.max(1, playbackRate);
          sessionWatched += Math.min(deltaVideo, creditCap);
        }
      }
      lastTick = now;
      lastTime = currentTime;
      return now;
    }
    function currentWatchState() {
      const duration = Number.isFinite(video.duration) ? video.duration : 0;
      const totalWatched = initialWatchedSeconds + sessionWatched;
      const watchedRatio = duration > 0 ? totalWatched / duration : 0;
      const positionRatio = duration > 0 ? video.currentTime / duration : 0;
      return { duration, totalWatched, watchedRatio, positionRatio };
    }
    function completionReady(state) {
      return state.duration > 0 && state.watchedRatio >= 0.85 && state.positionRatio >= 0.90;
    }
    function updateWatchProgress(options = {}) {
      const now = settleWatchCredit(options);
      const state = currentWatchState();
      refreshWatchStatus(state.duration, state.watchedRatio, state.positionRatio);
      if (!options.skipComplete && !sent && completionReady(state)) {
        markComplete('threshold');
      }
      return { ...state, now };
    }
    function maybeReportProgress(now) {
      // 两层节流缺一不可：
      //  1) 时间间隔：原来 10 秒一次，每次都会让后端写 watch_log.json / task.json，
      //     长片看两小时就是 720 次小文件写盘，和视频读盘抢 I/O（现场「一卡一卡」）。
      //     现在 30 秒，与后端进度落盘的节流口径一致。
      //  2) 增量门槛：暂停、缓冲、后台标签页时累计秒数根本不涨，以前照样每 10 秒
      //     发一次空上报；涨不够 5 秒就不发，空转的上报直接归零。
      if (now - lastReport < REPORT_INTERVAL_SECONDS) return;
      const totalWatchedNow = initialWatchedSeconds + sessionWatched;
      if (totalWatchedNow - lastReportWatched < REPORT_MIN_GROWTH_SECONDS) return;
      lastReport = now;
      lastReportWatched = totalWatchedNow;
      sendEvidence('progress');
    }
    function sendEvidence(eventName, useBeacon = false) {
      const payload = JSON.stringify(evidencePayload(eventName));
      if (useBeacon && navigator.sendBeacon) {
        const queued = navigator.sendBeacon('/mock', new Blob([payload], { type: 'application/json' }));
        if (queued) {
          return;
        }
      }
      fetch('/mock', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: payload,
        keepalive: true
      }).catch(() => {});
    }
    function completePayload(reason) {
      const payload = evidencePayload('complete');
      payload.complete_reason = reason || 'threshold';
      return payload;
    }
    function markComplete(reason, useBeacon = false) {
      if (sent) {
        return;
      }
      // 失败后退避重试：以前 sent 立刻复位、tick 每秒重发，状态栏就被
      // 「进度文案 ↔ 自动标记失败」来回覆盖，形成整段观看都在闪的现象。
      if (Date.now() < completeRetryAt) {
        return;
      }
      sent = true;
      const payload = completePayload(reason);
      const body = JSON.stringify(payload);
      if (useBeacon && navigator.sendBeacon) {
        const queued = navigator.sendBeacon('/mock', new Blob([body], { type: 'application/json' }));
        if (queued) {
          return;
        }
      }
      fetch('/mock', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body,
        keepalive: true
      })
        .then((response) => {
          if (!response.ok) {
            // 服务端的真实原因（窗口已冻结 / 计时未达标 …）必须让用户看到，
            // 不能只显示一句「自动标记失败」。
            return response.json()
              .then((data) => { throw new Error((data && data.error) || `学习记录保存失败（HTTP ${response.status}）`); })
              .catch((error) => {
                if (error instanceof Error && error.message) {
                  throw error;
                }
                throw new Error(`学习记录保存失败（HTTP ${response.status}）`);
              });
          }
          return response.json().catch(() => ({ ok: true }));
        })
        .then((result) => {
          completeError = '';
          completeRetryAt = 0;
          if (result && result.learning_session_expires_at) {
            learningSessionExpiresAt = Number(result.learning_session_expires_at);
            learningSessionDurationSeconds = Number(result.learning_session_duration_seconds || 0);
            refreshLearningSession();
          }
          // 核验完成即开启作答窗口（时长以后端返回为准），这里立刻把倒计时显示出来。
          if (result && result.answer_window && result.answer_window.enabled) {
            learningSessionExpiresAt = Number(result.answer_window.expires_at);
            learningSessionDurationSeconds = Number(result.answer_window.duration_seconds || 0);
            refreshLearningSession();
          }
          statusBox.className = 'ok';
          statusBox.textContent = '已自动标记完成，可以回到软件查看进度。';
          setWatchMeterPercent(100);
          if (watchPercent) {
            watchPercent.innerHTML = '<strong>有效观看：100%</strong>（已完成），播放位置已达标。';
          }
        })
        .catch((error) => {
          sent = false;
          completeError = String((error && error.message) || '自动标记失败');
          completeRetryAt = Date.now() + 15000;
          statusBox.className = 'warn';
          statusBox.textContent = `自动标记失败：${completeError}（15 秒后自动重试，也可以点「完成观看」）`;
        });
    }
    function tick() {
      if (onlineMode) {
        // 在线模式：视频在官方页播放，本地 video 无进度；状态由服务端权威计时回显
        if (onlineShared.opened && !sent && typeof onlineShared.refresh === 'function') {
          onlineShared.refresh();
        }
        return;
      }
      const state = updateWatchProgress();
      maybeReportProgress(state.now);
    }
    homeworkForm.addEventListener('input', scheduleDraftSave);
    homeworkForm.addEventListener('change', scheduleDraftSave);
    homeworkForm.querySelectorAll('.attachment-input[data-field-key]').forEach((input) => {
      input.addEventListener('change', async () => {
        const fieldKey = input.dataset.fieldKey || '';
        const files = Array.from(input.files || []);
        if (!fieldKey || files.length === 0) {
          return;
        }
        setAttachmentStatus(fieldKey, `正在上传 ${files.length} 个附件...`, 'warn');
        try {
          for (const file of files) {
            await uploadAttachment(fieldKey, file);
          }
          setAttachmentStatus(fieldKey, `已上传 ${files.length} 个附件`, 'ok');
          showToast(`附件已上传\n${files.map((file) => file.name).join('\n')}`);
        } catch (error) {
          setAttachmentStatus(fieldKey, error.message || '附件上传失败', 'warn');
          showToast(`附件上传失败\n${error.message || '请稍后重试'}`);
        } finally {
          input.value = '';
        }
      });
    });
    homeworkForm.addEventListener('click', async (event) => {
      const button = event.target.closest('.attachment-delete[data-field-key][data-saved-path]');
      if (!button) {
        return;
      }
      const fieldKey = button.dataset.fieldKey || '';
      const savedPath = button.dataset.savedPath || '';
      if (!fieldKey || !savedPath) {
        return;
      }
      button.disabled = true;
      setAttachmentStatus(fieldKey, '正在删除附件...', 'warn');
      try {
        await deleteAttachment(fieldKey, savedPath, button);
        setAttachmentStatus(fieldKey, '附件已删除', 'ok');
      } catch (error) {
        button.disabled = false;
        setAttachmentStatus(fieldKey, error.message || '附件删除失败', 'warn');
        showToast(`附件删除失败\n${error.message || '请稍后重试'}`);
      }
    });
    clearDraftButton.addEventListener('click', () => {
      clearDraft();
      homeworkForm.querySelectorAll('textarea[data-key]').forEach((textarea) => {
        textarea.value = '';
      });
      homeworkStatus.textContent = '本地草稿已清空。';
    });
    goSelfCheckButton.addEventListener('click', () => {
      // 播放页通常是嵌在主界面 <iframe> 里打开的，通知父窗口关掉播放器并切到
      // 「结果反馈」（自查）视图；独立打开（如系统浏览器）时退化为提示 + 关窗。
      try {
        if (window.parent && window.parent !== window) {
          window.parent.postMessage({ type: 'studycheck-go-selfcheck' }, '*');
          return;
        }
      } catch (_) { /* 跨域时走下面的兜底 */ }
      showToast('作业已保存。请回到 StudyCheck 主界面，在“作业与自查”中点击“自查并提交”。');
      window.close();
    });
    homeworkForm.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (!hasHomeworkFields) {
        homeworkStatus.textContent = '本视频没有书面作业，无需保存。';
        return;
      }
      const payload = collectHomeworkPayload();
      const filled = filledCount(payload);
      if (filled === 0) {
        homeworkStatus.textContent = '还没有填写内容，暂不保存空作业。';
        setDraftState('未填写内容', 'warn');
        showToast('还没有填写内容\n请先在右侧题目里填写答案，再点击“保存作业”。');
        return;
      }
      homeworkStatus.textContent = '正在保存...';
      try {
        const response = await fetch('/mock', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
        const data = await readJsonResponse(response);
        if (!response.ok || !data.ok) {
          throw new Error(data.error || '保存失败');
        }
        markSavedDraftSynced();
        const windowState = (data && data.answer_window) ? data.answer_window : {};
        if (windowState.pending) {
          const pendingWindowSeconds = Number(windowState.duration_seconds || learningSessionDurationSeconds || 0);
          const pendingWindowPhrase = pendingWindowSeconds > 0
            ? ('开启 ' + Math.round(pendingWindowSeconds / 60) + ' 分钟作答窗口')
            : '开启作答窗口';
          homeworkStatus.textContent = '作业已暂存。请先看完视频通过核验，系统会自动' + pendingWindowPhrase + '，窗口内还能继续修改。';
          showToast('作业已暂存\n请先看完视频并通过核验，之后会' + pendingWindowPhrase + '。');
        } else {
          homeworkStatus.textContent = '作业保存成功。可返回主界面进行自查与提交。';
          showToast('作业保存成功。');
        }
        goSelfCheckButton.disabled = false;
        goSelfCheckButton.textContent = '去自查';
      } catch (error) {
        const reason = (error && error.message) ? String(error.message) : '软件返回内容异常，请回到软件重新打开视频。';
        try { saveDraft(); } catch (draftError) { }
        homeworkStatus.textContent = '保存失败：' + reason;
        showToast('保存失败\n' + reason + '\n已填写的内容已暂存在本机草稿，重新打开视频会自动恢复。');
      }
    });
    /* ---------- 自绘播放控制条 ---------- */
    const playerControls = document.getElementById('playerControls');
    const playerSeek = document.getElementById('playerSeek');
    const playerFill = document.getElementById('playerFill');
    const playerMarker = document.getElementById('playerMarker');
    const playerTime = document.getElementById('playerTime');
    const playerPlay = document.getElementById('playerPlay');
    const playerPlayIcon = document.getElementById('playerPlayIcon');
    const playerMute = document.getElementById('playerMute');
    const playerFullscreen = document.getElementById('playerFullscreen');
    const playerRate = document.getElementById('playerRate');
    let playerDragging = false;
    let playerSeekWidth = 0;
    let lastMarkerX = '';
    function measurePlayerSeek() {
      playerSeekWidth = playerSeek ? playerSeek.clientWidth : 0;
    }
    measurePlayerSeek();
    if (playerSeek && typeof ResizeObserver === 'function') {
      new ResizeObserver(measurePlayerSeek).observe(playerSeek);
    }
    window.addEventListener('resize', measurePlayerSeek);
    document.addEventListener('fullscreenchange', measurePlayerSeek);
    // 上一次渲染的「是否暂停」。null 表示还没渲染过，第一次必须画。
    let lastPausedRendered = null;
    if (onlineMode && playerControls) {
      playerControls.hidden = true;
    }
    function formatClock(value) {
      const total = Math.max(0, Math.floor(Number(value) || 0));
      return Math.floor(total / 60) + ':' + String(total % 60).padStart(2, '0');
    }
    function positionPlayerMarker(ratio) {
      if (!playerSeek) return;
      const width = playerSeekWidth;
      const half = 11;
      const usable = Math.max(1, width - half * 2);
      const clamped = Math.max(0, Math.min(1, ratio));
      const cx = half + usable * clamped;
      const markerX = cx.toFixed(1) + 'px';
      if (markerX === lastMarkerX) return;
      lastMarkerX = markerX;
      playerMarker.style.left = markerX;
      playerFill.style.width = markerX;
      const pcCat = playerMarker.querySelector('.cat-wrap');
      if (pcCat) {
        pcCat.style.opacity = String(Math.max(0, Math.min(1, (cx - 65) / 26)));
      }
    }
    function syncPlayerControls() {
      const duration = Number.isFinite(video.duration) ? video.duration : 0;
      const ratio = duration > 0 ? (video.currentTime || 0) / duration : 0;
      positionPlayerMarker(ratio);
      if (playerTime) {
        const clock = formatClock(video.currentTime) + ' / ' + formatClock(duration);
        if (playerTime.textContent !== clock) playerTime.textContent = clock;
      }
      if (playerSeek) {
        const percent = String(Math.round(ratio * 100));
        if (playerSeek.getAttribute('aria-valuenow') !== percent) playerSeek.setAttribute('aria-valuenow', percent);
      }
      if (playerPlayIcon) {
        // 只在状态真的变了才重绘：timeupdate 每秒触发约 4 次，以前每次都换
        // innerHTML，等于每秒把按钮里的节点销毁重建 4 次（点击会被吞、还费性能）。
        const pausedNow = Boolean(video.paused);
        if (pausedNow !== lastPausedRendered) {
          lastPausedRendered = pausedNow;
          playerPlayIcon.innerHTML = pausedNow
            ? '<path d="M8 5v14l11-7z"/>'
            : '<path d="M7 5h4v14H7zM15 5h4v14h-4z"/>';
        }
      }
    }
    function seekPlayerFromPointer(event) {
      const rect = playerSeek.getBoundingClientRect();
      const ratio = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
      const duration = Number.isFinite(video.duration) ? video.duration : 0;
      if (duration > 0) {
        video.currentTime = ratio * duration;
      }
      syncPlayerControls();
    }
    if (playerSeek) {
      playerSeek.addEventListener('pointerdown', (event) => {
        playerDragging = true;
        playerSeek.setPointerCapture(event.pointerId);
        seekPlayerFromPointer(event);
      });
      playerSeek.addEventListener('pointermove', (event) => {
        if (playerDragging) seekPlayerFromPointer(event);
      });
      const endPlayerDrag = (event) => {
        playerDragging = false;
        try { playerSeek.releasePointerCapture(event.pointerId); } catch (err) {}
      };
      playerSeek.addEventListener('pointerup', endPlayerDrag);
      playerSeek.addEventListener('pointercancel', endPlayerDrag);
      playerSeek.addEventListener('keydown', (event) => {
        if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
        event.preventDefault();
        const step = event.key === 'ArrowRight' ? 5 : -5;
        const duration = Number.isFinite(video.duration) ? video.duration : 0;
        video.currentTime = Math.max(0, Math.min(duration, (video.currentTime || 0) + step));
        syncPlayerControls();
      });
    }
    if (playerPlay) {
      playerPlay.addEventListener('click', () => {
        if (video.paused) { video.play().catch(() => {}); } else { video.pause(); }
      });
    }
    if (playerMute) {
      playerMute.addEventListener('click', () => {
        video.muted = !video.muted;
        playerMute.style.opacity = video.muted ? '.55' : '1';
        playerMute.setAttribute('aria-label', video.muted ? '取消静音' : '静音');
      });
    }
    if (playerRate) {
      // 倍速：1.0 → 1.25 → 1.5 → 2.0 → 循环。
      // 计时侧按「视频时间轴前进量」累计绝对播放时长，倍率会如实放大
      // （2 倍速看 1 分钟记 2 分钟）；拖进度条依旧换不到时长，见 settleWatchCredit。
      const RATES = [1.0, 1.25, 1.5, 2.0];
      playerRate.addEventListener('click', () => {
        // 改倍速前先用「旧倍率」把这一段的观看结算掉。否则 2.0x→1.0x 时，
        // 上一次 tick 到现在的 deltaVideo 会被新倍率的 maxExpectedVideo 判成
        // seek 越界而整段丢弃（页面卡顿/后台节流 >2.5s 时必现）。
        settleWatchCredit();
        const current = Number.isFinite(video.playbackRate) && video.playbackRate > 0 ? video.playbackRate : 1;
        const next = RATES[(RATES.indexOf(current) + 1 + RATES.length) % RATES.length] ?? 1.0;
        video.playbackRate = next;
        playerRate.textContent = (Number.isInteger(next) ? next.toFixed(1) : String(next)) + 'x';
        playerRate.setAttribute('aria-label', '当前 ' + next + ' 倍速');
      });
    }
    if (playerFullscreen) {
      playerFullscreen.addEventListener('click', () => {
        const shell = document.querySelector('.video-shell');
        if (document.fullscreenElement) {
          document.exitFullscreen().catch(() => {});
        } else if (shell && shell.requestFullscreen) {
          shell.requestFullscreen().catch(() => {});
        }
      });
    }
    document.addEventListener('fullscreenchange', () => {
      if (playerFullscreen) {
        playerFullscreen.setAttribute('aria-label', document.fullscreenElement ? '退出全屏' : '全屏');
      }
      syncPlayerControls();
    });
    ['timeupdate', 'loadedmetadata', 'play', 'pause', 'ended', 'seeked'].forEach((eventName) => {
      video.addEventListener(eventName, syncPlayerControls);
    });
    window.addEventListener('resize', syncPlayerControls);
    syncPlayerControls();
    /* ---------- 小猫跑动循环：两条进度条共用同一组 6 帧 ---------- */
    const CAT_SHEET_URI = 'data:image/png;base64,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';
    const CAT_FRAME_COUNT = 12;
    const CAT_FPS = 24;              // 源视频 24fps，一个循环 12 帧 = 0.5 秒
    const CAT_IDLE_FRAME = 0;
    const CAT_IDLE_ALT_FRAME = 6;    // 暂停交叉淡入时用的另一条腿姿势
    const catFrameBoxes = [];
    const catAltBoxes = [];
    const catSpriteWidths = new WeakMap();
    document.querySelectorAll('.cat-frames').forEach((box) => {
      box.style.backgroundImage = 'url("' + CAT_SHEET_URI + '")';
      if (box.classList.contains('cat-alt')) catAltBoxes.push(box);
      else catFrameBoxes.push(box);
    });
    let catFrameClock = 0;
    let catFrameIndex = -1;
    let catFrameLast = 0;
    let catIdleOn = null;
    function layoutCatSprites() {
      catFrameBoxes.forEach((box) => {
        const width = box.clientWidth || 0;
        const height = box.clientHeight || 0;
        if (!width || !height) return;
        catSpriteWidths.set(box, width);
        box.style.backgroundSize = (width * CAT_FRAME_COUNT) + 'px ' + height + 'px';
        box.style.backgroundPositionX = (-Math.max(0, catFrameIndex) * width) + 'px';
      });
      catAltBoxes.forEach((box) => {
        const width = box.clientWidth || 0;
        const height = box.clientHeight || 0;
        if (!width || !height) return;
        catSpriteWidths.set(box, width);
        box.style.backgroundSize = (width * CAT_FRAME_COUNT) + 'px ' + height + 'px';
        box.style.backgroundPositionX = (-CAT_IDLE_ALT_FRAME * width) + 'px';
      });
    }
    function showCatFrame(index) {
      if (!catFrameBoxes.length) return;
      const next = ((index % CAT_FRAME_COUNT) + CAT_FRAME_COUNT) % CAT_FRAME_COUNT;
      if (next === catFrameIndex) return;
      catFrameIndex = next;
      catFrameBoxes.forEach((box) => {
        const width = catSpriteWidths.get(box) || 0;
        box.style.backgroundPositionX = (-next * width) + 'px';
      });
    }
    function setCatIdle(isIdle) {
      if (catIdleOn === isIdle) return;
      catIdleOn = isIdle;
      document.querySelectorAll('.pc-marker, .watch-marker').forEach((node) => {
        node.classList.toggle('is-idle', isIdle);
      });
    }
    function catFrameTick(now) {
      const delta = catFrameLast ? Math.min(0.1, (now - catFrameLast) / 1000) : 0;
      catFrameLast = now;
      if (!video.paused && !video.ended) {
        catFrameClock += delta * (video.playbackRate || 1);
        showCatFrame(Math.floor(catFrameClock * CAT_FPS));
        // 标记位置跟着每一帧更新，避免只在 timeupdate（约 4 次/秒）时跳动
        syncPlayerControls();
        setCatIdle(false);
      } else {
        showCatFrame(CAT_IDLE_FRAME);
        setCatIdle(true);
      }
      requestAnimationFrame(catFrameTick);
    }
    requestAnimationFrame(layoutCatSprites);
    window.addEventListener('resize', layoutCatSprites);
    requestAnimationFrame(catFrameTick);
    video.addEventListener('loadedmetadata', () => { tick(); sendEvidence('loaded'); });
    // D4：本地没有可用视频文件时，只提示「先拉取视频」，不给任何外部链接，
    // 也不进入官方页低监管链路（旧行为会把外链观看误记成学习进度）。
    if (needsDownload) {
      video.hidden = true;
      statusBox.className = 'warn';
      statusBox.textContent = '本地还没有这条视频：请先在软件里点「拉取视频」下载本条，再重新打开播放页。';
      const completeButton = document.getElementById('completeOnlineButton');
      if (completeButton) {
        completeButton.hidden = true;
      }
      const onlinePanelNode = document.getElementById('onlinePanel');
      if (onlinePanelNode) {
        onlinePanelNode.hidden = true;
      }
    }
    // ==== 播放托底：卡顿 / 打不开时给出可继续的路径 ====
    // 不猜原因、不自动补时长：只提供「重试本地播放 / 系统播放器打开 / 复制诊断」。
    const playbackHelp = document.getElementById('playbackHelp');
    const playbackHelpTitle = document.getElementById('playbackHelpTitle');
    const playbackHelpDetail = document.getElementById('playbackHelpDetail');
    const playbackHelpNote = document.getElementById('playbackHelpNote');
    const diagnosticsBox = document.getElementById('diagnosticsBox');
    const retryPlaybackButton = document.getElementById('retryPlaybackButton');
    const openExternalButton = document.getElementById('openExternalButton');
    const copyDiagnosticsButton = document.getElementById('copyDiagnosticsButton');
    const redownloadVideoButton = document.getElementById('redownloadVideoButton');
    const deleteVideoButton = document.getElementById('deleteVideoButton');
    const playbackItemId = "test";
    let stallTimer = null;
    let stallCount = 0;
    // 卡顿/解码失败仅标记播放不可用，不能改用墙钟补足本地视频的观看时长。
    // 恢复实际播放后，继续按媒体进度累计有效观看。
    let degradedPlayback = false;
    function markDegradedPlayback(reasonText) {
      if (degradedPlayback) return;
      degradedPlayback = true;
      try {
        sendEvidence('progress');
      } catch (error) {
        /* 忽略：上报失败不影响播放 */
      }
      if (playbackHelpNote) {
        playbackHelpNote.hidden = false;
        playbackHelpNote.textContent = (reasonText || '当前播放不稳定；画面恢复后才继续累计有效观看时长。');
      }
    }
    function showPlaybackHelp(titleText, detailText, options) {
      if (!playbackHelp) return;
      const opts = options || {};
      playbackHelp.hidden = false;
      if (playbackHelpTitle) playbackHelpTitle.textContent = titleText;
      if (playbackHelpDetail) playbackHelpDetail.textContent = detailText;
      if (openExternalButton) openExternalButton.hidden = !opts.allowExternal;
      if (redownloadVideoButton) redownloadVideoButton.hidden = !opts.allowVideoActions;
      if (deleteVideoButton) deleteVideoButton.hidden = !opts.allowVideoActions;
      if (playbackHelpNote) {
        playbackHelpNote.hidden = !opts.note;
        playbackHelpNote.textContent = opts.note || '';
      }
    }
    function hidePlaybackHelp() {
      if (playbackHelp) playbackHelp.hidden = true;
      if (playbackHelpNote) playbackHelpNote.hidden = true;
    }
    // 时长对不上时给学生的两条自救路径：重新下载这条 / 删除文件。
    // 服务端接口还没上线时要安静降级，不能白屏、不能抛未捕获异常。
    async function postVideoFileAction(path) {
      try {
        const response = await fetch(path, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ video_id: playbackItemId, force: true })
        });
        if (response.status === 404) return { ok: false };
        let data = null;
        try { data = await response.json(); } catch (jsonError) { data = null; }
        return data || { ok: false };
      } catch (error) {
        return { ok: false };
      }
    }
    function showVideoFileActionNote(text) {
      if (!playbackHelpNote) return;
      playbackHelpNote.hidden = false;
      playbackHelpNote.textContent = text;
    }
    if (redownloadVideoButton) {
      redownloadVideoButton.addEventListener('click', async () => {
        redownloadVideoButton.disabled = true;
        const result = await postVideoFileAction('/api/playback/redownload');
        redownloadVideoButton.disabled = false;
        if (!result || !result.ok) {
          showVideoFileActionNote('暂不可用，请回软件里重新下载这条视频');
          return;
        }
        showVideoFileActionNote('已开始重新下载这条视频，下载完成后刷新本页即可。');
      });
    }
    if (deleteVideoButton) {
      deleteVideoButton.addEventListener('click', async () => {
        // confirm 是原生模态、阻塞 JS 事件循环，视频仍在媒体线程上播，下一拍 credit 会被
        // maxWatchCreditSeconds 截断，学生白亏观看时长。先暂停再弹窗；确认后不自动恢复
        // （自动 play() 会被自动播放策略拦成 NotAllowedError，等于再造一个未捕获异常）。
        if (!video.paused) { video.pause(); }
        if (!window.confirm('确定删除这条视频的下载文件吗？你的答题内容不会丢，删除后需要重新下载才能继续观看。')) return;
        deleteVideoButton.disabled = true;
        const result = await postVideoFileAction('/api/playback/delete-video');
        deleteVideoButton.disabled = false;
        if (!result || !result.ok) {
          showVideoFileActionNote('暂不可用，请回软件里重新下载这条视频');
          return;
        }
        showVideoFileActionNote('文件已删除，请回软件里重新下载这条视频后再继续观看。');
      });
    }
    // 时长探针：浏览器读到的时长和课程卡声明差太多，基本是下载到了错误的选集。
    let durationMismatchNotified = false;
    function checkDurationMismatch() {
      if (durationMismatchNotified) return;
      if (onlineMode) return;
      if (!video.src) return;
      if (!(declaredDuration > 0)) return;
      const fileDuration = Number(video.duration) || 0;
      if (!(fileDuration > 0)) return;
      const deviation = Math.abs(fileDuration - declaredDuration) / declaredDuration;
      if (deviation <= 0.25) return;
      durationMismatchNotified = true;
      showPlaybackHelp(
        '这个视频文件和课程卡对不上',
        '课程卡声明 ' + Math.round(declaredDuration / 60) + ' 分钟，浏览器读到 ' + Math.round(fileDuration / 60) + ' 分钟，'
          + '大概率下载到了错误的选集；完成判定按实际文件时长计算，请重新下载这条视频。',
        { allowExternal: false, allowVideoActions: true, note: '重新下载会替换当前文件，已填写的作业内容不受影响。' }
      );
    }
    video.addEventListener('loadedmetadata', checkDurationMismatch);
    let stallHelpVisible = false;
    let retryMetadataHandler = null;
    let retryResumeAt = null;
    let retryGeneration = 0;
    function playbackHasStopped() {
      return video.paused || video.ended || video.seeking || onlineMode;
    }
    function beginStallWatch() {
      if (stallTimer || playbackHasStopped()) return;
      const positionAtStart = Number(video.currentTime) || 0;
      stallTimer = setTimeout(() => {
        stallTimer = null;
        // A waiting/stalled event alone is not evidence of a frozen picture.
        // Pausing, seeking, or making media progress cancels this incident.
        if (playbackHasStopped()) return;
        if ((Number(video.currentTime) || 0) - positionAtStart > 0.15) return;
        stallCount += 1;
        stallHelpVisible = true;
        showPlaybackHelp(
          '播放停住了',
          stallCount >= 2
            ? '视频时间连续没有前进。请重试本地播放；仍不能恢复时可复制诊断。'
            : '视频时间已停止前进。请点「重试本地播放」从当前位置继续。',
          { allowExternal: !onlineMode, note: '卡住期间不累计有效观看时长；恢复后继续累计。系统播放器观看不计入软件记录。' }
        );
        if (stallCount >= 2) {
          markDegradedPlayback('当前画面停住，学习计时已暂停；恢复播放后继续累计。');
        }
      }, 4000);
    }
    function endStallWatch() {
      if (stallTimer) { clearTimeout(stallTimer); stallTimer = null; }
    }
    let lastRecoveryPosition = Number(video.currentTime) || 0;
    function clearRecoveredStall() {
      const position = Number(video.currentTime) || 0;
      if (!playbackHasStopped() && position - lastRecoveryPosition > 0.15) {
        endStallWatch();
        if (stallHelpVisible) {
          stallHelpVisible = false;
          stallCount = 0;
          degradedPlayback = false;
          if (!durationMismatchNotified) hidePlaybackHelp();
        }
      }
      lastRecoveryPosition = position;
    }
    ['waiting', 'stalled'].forEach(name => video.addEventListener(name, beginStallWatch));
    ['playing', 'canplay', 'seeked', 'pause', 'seeking', 'ended', 'emptied', 'abort'].forEach(name => video.addEventListener(name, endStallWatch));
    video.addEventListener('timeupdate', clearRecoveredStall);
    video.addEventListener('error', () => {
      endStallWatch();
      markDegradedPlayback('这个文件播放出错，学习计时已暂停；请重试本地播放。系统播放器观看不计入软件记录。');
    });
    if (retryPlaybackButton) retryPlaybackButton.addEventListener('click', () => {
      const observedPosition = Number(video.currentTime) || 0;
      // load() 会把 currentTime 重置为 0；连续重试时保留尚未恢复的原位置。
      const resumeAt = observedPosition > 0 ? observedPosition : (retryResumeAt ?? observedPosition);
      retryResumeAt = resumeAt;
      const generation = ++retryGeneration;
      endStallWatch();
      if (retryMetadataHandler) video.removeEventListener('loadedmetadata', retryMetadataHandler);
      hidePlaybackHelp();
      stallHelpVisible = false;
      stallCount = 0;
      retryMetadataHandler = function restoreRetryPosition() {
        video.removeEventListener('loadedmetadata', restoreRetryPosition);
        if (generation !== retryGeneration) return;
        retryMetadataHandler = null;
        retryResumeAt = null;
        if (Number.isFinite(video.duration) && resumeAt < video.duration - 1) {
          try { video.currentTime = resumeAt; } catch (error) { /* The browser may not be ready to seek yet. */ }
        }
        video.play().catch(() => {
          showPlaybackHelp('点击播放继续', '文件已重新加载。请点击视频下方的播放按钮继续观看。', { allowExternal: !onlineMode });
        });
      };
      video.addEventListener('loadedmetadata', retryMetadataHandler);
      try {
        video.load();
      } catch (error) {
        video.removeEventListener('loadedmetadata', retryMetadataHandler);
        retryMetadataHandler = null;
        showPlaybackHelp('重试失败', '播放器无法重新加载这个文件，请复制诊断。', { allowExternal: !onlineMode });
      }
    });
    if (openExternalButton) openExternalButton.addEventListener('click', async () => {
      try {
        const response = await fetch('/api/playback/external', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ item_id: playbackItemId }),
        });
        const payload = await response.json();
        if (!payload.ok) throw new Error(payload.error || '无法打开系统播放器');
        if (playbackHelpNote) {
          playbackHelpNote.hidden = false;
          playbackHelpNote.textContent = (payload.result && payload.result.note) || '已用系统播放器打开。';
        }
      } catch (error) {
        if (playbackHelpNote) {
          playbackHelpNote.hidden = false;
          playbackHelpNote.textContent = '打开失败：' + error.message;
        }
      }
    });
    if (copyDiagnosticsButton) copyDiagnosticsButton.addEventListener('click', async () => {
      copyDiagnosticsButton.disabled = true;
      try {
        const response = await fetch('/api/playback/diagnostics?item_id=' + encodeURIComponent(playbackItemId));
        const payload = await response.json();
        if (!payload.ok) throw new Error(payload.error || '无法读取诊断信息');
        const detail = payload.result || {};
        const media = detail.media || {};
        const watch = detail.watch || {};
        const file = detail.file || {};
        const mediaLine = media.error
          ? ('探测失败 - ' + media.error)
          : ('时长 ' + (media.duration || 0) + 's，视频流 ' + (media.has_video ? '有' : '无')
             + '，音轨 ' + (media.has_audio ? ('有（' + (media.audio_codec || '未知') + '）') : '无'));
        const buffered = (video.buffered && video.buffered.length)
          ? (video.buffered.start(0).toFixed(1) + '-' + video.buffered.end(video.buffered.length - 1).toFixed(1))
          : '无';
        const timing = media.av_timing || {};
        const quality = (typeof video.getVideoPlaybackQuality === 'function') ? video.getVideoPlaybackQuality() : null;
        const fmt = value => (value === null || value === undefined || value === '') ? '未知' : value;
        const lines = [
          'StudyCheck 播放诊断',
          '时间：' + new Date().toLocaleString(),
          '视频：' + (detail.title || '') + '（#' + (detail.video_number || 0) + '，' + (detail.day_key || '') + '）',
          '文件：' + (file.path || '无'),
          '文件存在：' + (file.exists ? '是' : '否') + '，大小 ' + (file.size_bytes || 0) + ' bytes',
          '媒体：' + mediaLine,
          '时长一致性：文件 ' + fmt(media.duration) + 's / 浏览器 '
            + fmt(Number(video.duration) > 0 ? Number(video.duration).toFixed(1) : '') + 's / 卡内声明 '
            + (declaredDuration > 0 ? declaredDuration + 's' : '未知') + '，偏差 '
            + ((declaredDuration > 0 && Number(video.duration) > 0)
              ? (Math.round(Math.abs(Number(video.duration) - declaredDuration) / declaredDuration * 100) + '%')
              : '无法计算'),
          '音画时间戳：视频起点 ' + fmt(timing.video_start) + 's，音频起点 ' + fmt(timing.audio_start)
            + 's，差 ' + fmt(timing.offset_seconds) + 's（容器时间戳，不等同播放错位）',
          '流时长：视频 ' + fmt(timing.video_stream_duration) + 's，音频 ' + fmt(timing.audio_stream_duration) + 's',
          '观看：有效 ' + Math.round((watch.effective_watch_ratio || 0) * 100) + '%，位置 ' + Math.round((watch.max_position_ratio || 0) * 100) + '%',
          '播放器：readyState=' + video.readyState + '，networkState=' + video.networkState + '，ended=' + video.ended,
          '当前位置：' + (video.currentTime || 0).toFixed(1) + 's，缓冲区间：' + buffered,
          '丢帧：' + (quality ? (quality.droppedVideoFrames + ' / ' + quality.totalVideoFrames) : '浏览器不支持统计'),
          '错误：' + (video.error ? (video.error.code + ' ' + (video.error.message || '')) : '无'),
          '系统：' + ((detail.runtime && detail.runtime.os) || '未知'),
        ];
        const text = lines.join('\n');
        if (diagnosticsBox) { diagnosticsBox.hidden = false; diagnosticsBox.value = text; }
        try {
          await navigator.clipboard.writeText(text);
          if (playbackHelpNote) {
            playbackHelpNote.hidden = false;
            playbackHelpNote.textContent = '诊断信息已复制，可以直接发给老师。';
          }
        } catch (error) {
          if (playbackHelpNote) {
            playbackHelpNote.hidden = false;
            playbackHelpNote.textContent = '已生成诊断信息，请从下方文本框手动复制。';
          }
        }
      } catch (error) {
        if (playbackHelpNote) {
          playbackHelpNote.hidden = false;
          playbackHelpNote.textContent = '读取诊断失败：' + error.message;
        }
      } finally {
        copyDiagnosticsButton.disabled = false;
      }
    });
    video.addEventListener('error', () => {
      statusBox.className = 'warn';
      if (onlineMode) {
        statusBox.textContent = '在线视频服务暂时不可用，你的作业没有被判定为不合格。请稍后重试，或联系老师。';
        showPlaybackHelp('在线视频打不开', '可以点「复制诊断」把信息发给老师；网络恢复后重新打开本页即可。', { allowExternal: false });
      } else {
        statusBox.textContent = '本地视频文件不存在，可能已被移动或删除。请重新下载该视频后再播放。';
        showPlaybackHelp('视频打不开', '文件可能已被移动、删除或损坏。先点「重试本地播放」；仍然不行请回到软件里重新下载这条视频。', { allowExternal: true, note: '系统播放器打开只看画面，这段时长不会计入软件内的观看记录。' });
      }
    });
    video.addEventListener('loadedmetadata', () => {
      if (initialLastPositionSeconds > 0 && Number.isFinite(video.duration) && initialLastPositionSeconds < video.duration - 3) {
        try {
          video.currentTime = initialLastPositionSeconds;
        } catch (error) {
          // Some browsers block seeking before enough metadata is buffered.
        }
      }
      if (initialCompleted && !windowReopenable) {
        statusBox.className = 'ok';
        statusBox.textContent = '这个视频之前已经完成，本页会继续显示已保存的观看记录。';
      }
    });
    video.addEventListener('play', () => { settleWatchCredit(); sendEvidence('play'); });
    video.addEventListener('pause', () => { updateWatchProgress({ forceActive: true }); sendEvidence('pause'); });
    video.addEventListener('seeking', () => { updateWatchProgress(); sendEvidence('seek'); });
    video.addEventListener('timeupdate', () => {
      const state = updateWatchProgress();
      maybeReportProgress(state.now);
    });
    video.addEventListener('ended', () => {
      tick();
    });
    window.addEventListener('beforeunload', () => {
      if (draftTimer) {
        clearTimeout(draftTimer);
        draftTimer = null;
      }
      if (draftDirty) {
        saveDraft();
      }
      if (onlineMode) {
        sendEvidence('close', true);
        return;
      }
      const state = updateWatchProgress({ skipComplete: true });
      if (!sent && completionReady(state)) {
        markComplete('close', true);
      }
      sendEvidence('close', true);
    });
    restoreDraft();
    refreshLearningSession();
    if (learningSessionExpiresAt && Number(learningSessionExpiresAt) <= Date.now() / 1000) pollResubmit();
    setInterval(refreshLearningSession, 1000);
    setInterval(tick, 1000);
    if (onlineMode) {
      // 抖音在线模式：优先尝试内嵌官方页；失败则引导新标签打开。
      // 播放/观看发生在抖音官方页，本页只负责服务端权威计时回显与完成。
      video.hidden = true;
      const onlinePanel = document.getElementById('onlinePanel');
      const officialFrame = document.getElementById('officialFrame');
      const openOfficialButton = document.getElementById('openOfficialButton');
      const completeOnlineButton = document.getElementById('completeOnlineButton');
      const onlineLead = document.getElementById('onlineLead');
      const onlineTimer = document.getElementById('onlineTimer');
      const onlineBrand = document.getElementById('onlineBrand');
      if (onlinePanel) {
        onlinePanel.hidden = false;
      }
      let officialOpened = false;      // 用户是否已开始观看（内嵌成功或点了新标签打开）
      let iframeLoaded = false;       // 内嵌是否真正加载成功
      let embedFailed = false;        // 内嵌失败（超时/拒绝）
      let lastServerTimer = null;     // 服务端权威计时器最近一次回显
      let serverEligible = false;     // 服务端计时是否已达标
      let onlineHeartbeatTimer = null;
      // 写入共享状态，供 tick / beforeunload 使用
      onlineShared.opened = false;
      onlineShared.refresh = function () { refreshOnlineStatus(); };

      function refreshOnlineStatus() {
        if (!lastServerTimer) {
          return;
        }
        const effective = Number(lastServerTimer.effective_seconds || 0);
        const required = Number(lastServerTimer.required_seconds || 0);
        serverEligible = Boolean(lastServerTimer.eligible);
        const ratio = required > 0 ? Math.min(1, effective / required) : 0;
        setWatchMeterPercent(ratio * 100);
        if (watchPercent) {
          watchPercent.innerHTML = `<strong>有效观看：${Math.floor(ratio * 100)}%</strong>（服务端累计 ${Math.floor(effective)}/${Math.floor(required)} 秒）`;
        }
        if (completeOnlineButton) {
          if (serverEligible && officialOpened && !sent) {
            completeOnlineButton.disabled = false;
            completeOnlineButton.classList.add('ready');
          } else {
            completeOnlineButton.disabled = true;
            completeOnlineButton.classList.remove('ready');
          }
        }
        if (onlineTimer) {
          onlineTimer.hidden = false;
          onlineTimer.textContent = serverEligible
            ? '服务端计时已达标，正在自动开放作业提交权限。'
            : `服务端累计有效观看 ${Math.floor(effective)}/${Math.floor(required)} 秒，继续观看即可达标。`;
        }
        // 抖音官方页无法读取媒体 ended 事件。服务端权威计时达标即是
        // 低监管模式的完成凭据，必须自动落盘，否则主程序永远仍视为未完成。
        if (serverEligible && officialOpened && !sent) {
          markComplete('official_page_server_eligible');
        }
      }

      function startOnlineTiming() {
        if (sent) {
          return;
        }
        if (!officialOpened) {
          officialOpened = true;
          onlineShared.opened = true;
          if (onlineBrand) {
            onlineBrand.hidden = true;
          }
          if (onlineLead) {
            onlineLead.textContent = '已打开官方页面。请保持本页和官方页面都不要关闭；本页会显示服务端计时状态。';
          }
          statusBox.className = '';
          statusBox.textContent = '已开始官方页计时；由于跨域限制，本次为降级监控。';
          sendEvidence('play');
          sendProgressWithTimer();
        }
      }

      async function sendProgressWithTimer() {
        try {
          const response = await fetch('/mock', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(evidencePayload('progress')),
            keepalive: true
          });
          const data = await response.json().catch(() => null);
          if (data && data.authoritative_timer && typeof data.authoritative_timer === 'object') {
            lastServerTimer = data.authoritative_timer;
            refreshOnlineStatus();
          }
        } catch (error) {
          // 网络异常时静默，等待下个心跳
        }
      }

      // 官方页禁止跨域嵌套时会产生空白或半加载界面，因此降级路线不再自动塞入 iframe。
      // 用户明确点击后才打开新标签；可解析的抖音任务不会进入这里，而是使用本地流式播放器。
      if (officialFrame) {
        officialFrame.hidden = true;
        officialFrame.removeAttribute('src');
      }
      if (onlineLead) {
        onlineLead.textContent = '当前链接需要在抖音官方页面播放。点击下方整块按钮即可打开；返回本页后会继续显示学习计时。';
      }
      if (openOfficialButton) {
        openOfficialButton.addEventListener('click', () => {
          if (!onlineUrl) {
            statusBox.className = 'warn';
            statusBox.textContent = '缺少官方页面地址，请回到软件重新打开该视频。';
            return;
          }
          window.open(onlineUrl, '_blank', 'noopener');
          startOnlineTiming();
        });
      }
      if (completeOnlineButton) {
        completeOnlineButton.addEventListener('click', () => {
          if (!officialOpened) {
            statusBox.textContent = '请先打开官方页面（等待内嵌加载或点击「在新标签打开」）后再完成。';
            return;
          }
          if (sent) {
            statusBox.className = 'ok';
            statusBox.textContent = '已完成，请回到软件查看进度。';
            return;
          }
          if (!serverEligible) {
            statusBox.className = 'warn';
            statusBox.textContent = '服务端学习计时尚未达标，请继续观看官方页面，达标后「完成观看」会自动亮起。';
            return;
          }
          markComplete('official_page_confirm');
        });
      }
      // 在线模式下每 5 秒向服务端回报心跳，回显权威计时
      onlineHeartbeatTimer = setInterval(() => {
        if (!sent) {
          sendProgressWithTimer();
        }
      }, 5000);
    }
  