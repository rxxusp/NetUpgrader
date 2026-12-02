(() => {
  "use strict";

  const state = {
    status: null,
    history: [],
    weeklyReport: null,
    settingsOpen: false,
    currentDraft: null,
    hasPassword: false,
    chartRange: "14",
    theme: "auto",
  };

  const $ = (id) => document.getElementById(id);

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function applyTheme(theme) {
    const valid = ["auto", "light", "dark"].includes(theme) ? theme : "auto";
    state.theme = valid;
    if (valid === "auto") {
      document.documentElement.removeAttribute("data-theme");
    } else {
      document.documentElement.setAttribute("data-theme", valid);
    }
    try {
      localStorage.setItem("netupgrader_theme", valid);
    } catch (_err) {
      // ignore storage restrictions
    }
    const btn = $("theme-toggle-btn");
    if (btn) {
      btn.textContent = `Theme: ${valid.charAt(0).toUpperCase() + valid.slice(1)}`;
    }
  }

  function initTheme() {
    let saved = "auto";
    try {
      saved = localStorage.getItem("netupgrader_theme") || "auto";
    } catch (_err) {
      saved = "auto";
    }
    applyTheme(saved);
  }

  function showToast(message, kind = "info") {
    const el = $("toast");
    el.textContent = message;
    el.className = `toast toast-${kind}`;
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => {
      el.classList.add("hidden");
    }, 5200);
  }

  async function apiRequest(url, options = {}) {
    const opts = {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    };
    const response = await fetch(url, opts);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.error || `Request failed (${response.status})`);
    }
    return data;
  }

  function formatDateTime(iso) {
    if (!iso) return "—";
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return iso;
    return dt.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
  }

  function formatNum(val, digits = 1) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
    return Number(val).toFixed(digits);
  }

  function connBadgeHtml(conn) {
    const normalized = String(conn || "unknown").toLowerCase();
    if (normalized === "wired") return '<span class="pill pill-success">Wired</span>';
    if (normalized === "wifi") return '<span class="pill pill-info">Wi-Fi</span>';
    if (normalized === "vpn") return '<span class="pill pill-warning">VPN</span>';
    return '<span class="pill pill-muted">Unknown</span>';
  }

  function populatePresetsAndISPs(statusData) {
    const datalist = $("isp-datalist");
    datalist.innerHTML = "";
    (statusData.isp_directory || []).forEach((entry) => {
      const opt = document.createElement("option");
      opt.value = entry.name;
      datalist.appendChild(opt);
    });

    const presetSelect = $("cfg-email-preset");
    if (presetSelect.options.length <= 1) {
      Object.entries(statusData.smtp_presets || {}).forEach(([key, preset]) => {
        const opt = document.createElement("option");
        opt.value = key;
        opt.textContent = (preset && preset.label) || (key.charAt(0).toUpperCase() + key.slice(1));
        presetSelect.appendChild(opt);
      });
    }
  }

  function fillConfigForm(cfg) {
    $("cfg-provider-name").value = cfg.provider_name || "";
    $("cfg-provider-email").value = cfg.provider_email || "";
    $("cfg-plan-download").value = cfg.plan_download_mbps > 0 ? cfg.plan_download_mbps : "";
    $("cfg-plan-upload").value = cfg.plan_upload_mbps > 0 ? cfg.plan_upload_mbps : "";
    $("cfg-country").value = cfg.country || "US";
    $("cfg-customer-name").value = cfg.customer_name || "";
    $("cfg-account-number").value = cfg.account_number || "";
    $("cfg-skip-on-vpn").checked = cfg.skip_on_vpn !== false;
    $("cfg-confirm-before-send").checked = cfg.confirm_before_send !== false;
    $("cfg-preferred-engine").value = cfg.preferred_engine || "auto";

    $("cfg-eval-days").value = cfg.evaluation_days || 14;
    $("cfg-min-tests").value = cfg.min_tests || 200;
    $("cfg-threshold-pct").value = cfg.threshold_percent || 80;
    $("cfg-busy-mbps").value = cfg.busy_threshold_mbps ?? 5;

    const email = cfg.email || {};
    state.hasPassword = Boolean(email.has_password);
    $("cfg-email-enabled").checked = Boolean(email.enabled);
    $("cfg-email-username").value = email.username || "";
    $("cfg-email-from").value = email.from_address || "";
    $("cfg-smtp-host").value = email.smtp_host || "";
    $("cfg-smtp-port").value = email.smtp_port || 587;
    $("cfg-smtp-tls").checked = email.use_tls !== false;
    $("cfg-smtp-ssl").checked = Boolean(email.use_ssl);
    $("cfg-weekly-report-email").checked = Boolean(cfg.weekly_report_email);

    const pwInput = $("cfg-email-password");
    pwInput.value = "";
    pwInput.placeholder = state.hasPassword
      ? "Saved (leave blank to keep)"
      : "Enter password or app password";

    // Match preset if host matches
    const presets = (state.status && state.status.smtp_presets) || {};
    let matchedPreset = "custom";
    for (const [key, preset] of Object.entries(presets)) {
      if (preset.smtp_host && preset.smtp_host === email.smtp_host) {
        matchedPreset = key;
        break;
      }
    }
    $("cfg-email-preset").value = matchedPreset;
    $("smtp-preset-note").textContent =
      matchedPreset !== "custom" && presets[matchedPreset]?.help_note
        ? presets[matchedPreset].help_note
        : "";

    $("email-fields-panel").classList.toggle("hidden", !email.enabled);
  }

  function formatPlatform(platform) {
    const key = String(platform || "").toLowerCase();
    if (key === "macos" || key === "darwin") return "macOS";
    if (key === "windows" || key === "win32") return "Windows";
    if (key === "linux") return "Linux";
    return platform || "your computer";
  }

  function renderSchedule(schedule) {
    const installed = Boolean(schedule && schedule.installed);
    const platform = formatPlatform(schedule && schedule.platform);
    const badge = $("schedule-badge");
    badge.textContent = installed ? "Hourly Checks: On" : "Hourly Checks: Off";
    badge.className = `pill ${installed ? "pill-success" : "pill-muted"}`;

    const btn = $("toggle-schedule-btn");
    btn.textContent = installed
      ? "Disable Hourly Background Checks"
      : "Enable Hourly Background Checks";
    btn.dataset.installed = installed ? "true" : "false";

    $("schedule-detail-text").textContent = installed
      ? `Active on ${platform}. ${schedule.details || ""}`
      : `Runs a quiet speed test once per hour on ${platform} (automatically skipped when your network is busy).`;
  }

  function renderDashboard(data) {
    const cfg = data.config;
    const s14 = data.summary_14d;
    const s7 = data.summary_7d;

    // Header subtitle
    if (cfg.provider_name && cfg.plan_download_mbps > 0) {
      $("header-isp-subtitle").textContent =
        `${cfg.provider_name} • ${cfg.plan_download_mbps} Mbps Down / ${cfg.plan_upload_mbps || 0} Mbps Up`;
    } else if (cfg.provider_name) {
      $("header-isp-subtitle").textContent = cfg.provider_name;
    } else {
      $("header-isp-subtitle").textContent = "Internet Speed Watchdog";
    }

    // Global status pill
    const globalPill = $("global-status-pill");
    if (!cfg.setup_complete) {
      globalPill.textContent = "Setup Needed";
      globalPill.className = "pill pill-info";
    } else if (s14.should_complain) {
      globalPill.textContent = "Ready to Complain";
      globalPill.className = "pill pill-danger";
    } else if (s14.total_tests < (cfg.min_tests || 200)) {
      globalPill.textContent = "Gathering Data";
      globalPill.className = "pill pill-info";
    } else {
      globalPill.textContent = "Healthy";
      globalPill.className = "pill pill-success";
    }

    // Setup card visibility
    const showSetup = !cfg.setup_complete || state.settingsOpen;
    $("setup-card").classList.toggle("hidden", !showSetup);
    $("setup-card-title").textContent = cfg.setup_complete ? "Settings" : "Quick Setup";
    $("close-settings-btn").classList.toggle("hidden", !cfg.setup_complete);

    // Pending / ready complaint banner
    const showBanner = Boolean(s14.should_complain || data.pending_complaint);
    $("complaint-ready-banner").classList.toggle("hidden", !showBanner);
    if (showBanner) {
      $("complaint-banner-detail").textContent =
        `Average download is ${formatNum(s14.avg_download_mbps)} Mbps (${formatNum(s14.download_pct_of_plan, 0)}% of your ${cfg.plan_download_mbps} Mbps plan) across ${s14.total_tests} tests. Review before sending.`;
    }

    // Card 1: Average Download vs Plan
    const avgDownEl = $("stat-avg-down");
    const pctPill = $("stat-pct-pill");
    const fill = $("stat-progress-fill");
    const thresholdMarker = $("stat-threshold-marker");
    thresholdMarker.style.left = `${Math.min(100, Math.max(5, cfg.threshold_percent || 80))}%`;

    if (s14.total_tests > 0) {
      avgDownEl.innerHTML = `${formatNum(s14.avg_download_mbps)} <span class="stat-unit">Mbps</span>`;
      const jitterSuffix = s14.avg_jitter_ms > 0 ? ` (jitter ${formatNum(s14.avg_jitter_ms, 0)} ms)` : "";
      if (cfg.plan_download_mbps > 0) {
        const pct = Math.max(0, Number(s14.download_pct_of_plan || 0));
        pctPill.textContent = `${pct.toFixed(0)}% of plan`;
        const healthy = pct >= (cfg.threshold_percent || 80);
        pctPill.className = `pill ${healthy ? "pill-success" : "pill-warning"}`;
        fill.style.width = `${Math.min(100, pct)}%`;
        fill.className = `progress-fill ${healthy ? "is-healthy" : "is-low"}`;
        $("stat-plan-meta").textContent =
          `Plan: ${cfg.plan_download_mbps} Mbps • Consistency: ${formatNum(s14.consistency_pct, 0)}% • P10: ${formatNum(s14.p10_download_mbps)} Mbps • Ping: ${formatNum(s14.avg_ping_ms, 0)} ms${jitterSuffix}`;
      } else {
        pctPill.textContent = "No plan set";
        pctPill.className = "pill pill-muted";
        fill.style.width = "0%";
        $("stat-plan-meta").textContent =
          `Median: ${formatNum(s14.median_download_mbps)} Mbps • Avg Upload: ${formatNum(s14.avg_upload_mbps)} Mbps • Ping: ${formatNum(s14.avg_ping_ms, 0)} ms${jitterSuffix}`;
      }
    } else {
      avgDownEl.innerHTML = `— <span class="stat-unit">Mbps</span>`;
      pctPill.textContent = "No tests yet";
      pctPill.className = "pill pill-muted";
      fill.style.width = "0%";
      $("stat-plan-meta").textContent = cfg.plan_download_mbps > 0
        ? `Promised plan: ${cfg.plan_download_mbps} Mbps down / ${cfg.plan_upload_mbps || 0} Mbps up`
        : "Set your plan speed in Settings to compare.";
    }

    // Card 2: Connection Quality & Type
    const connBadge = $("stat-conn-badge");
    if (s14.total_tests > 0) {
      const mostlyWired = s14.wired_count >= s14.wifi_count && s14.wired_count > 0;
      const mostlyWifi = s14.wifi_count > s14.wired_count;
      if (mostlyWired) {
        connBadge.textContent = "Mostly Wired";
        connBadge.className = "pill pill-success";
      } else if (mostlyWifi) {
        connBadge.textContent = "Mostly Wi-Fi";
        connBadge.className = "pill pill-info";
      } else {
        connBadge.textContent = "Unknown Link";
        connBadge.className = "pill pill-muted";
      }
      $("stat-conn-summary").textContent = `${s14.wired_count} Wired • ${s14.wifi_count} Wi-Fi`;
      const parts = [];
      if (s14.wired_avg_download_mbps !== null && s14.wired_avg_download_mbps !== undefined) {
        parts.push(`Wired avg ${formatNum(s14.wired_avg_download_mbps)} Mbps`);
      }
      if (s14.wifi_avg_download_mbps !== null && s14.wifi_avg_download_mbps !== undefined) {
        parts.push(`Wi-Fi avg ${formatNum(s14.wifi_avg_download_mbps)} Mbps`);
      }
      if (s14.skipped_tests > 0) {
        parts.push(`${s14.skipped_tests} skipped (busy)`);
      }
      $("stat-conn-detail").textContent = parts.join(" • ") || "Connection breakdown recorded.";
    } else {
      connBadge.textContent = "Waiting";
      connBadge.className = "pill pill-muted";
      $("stat-conn-summary").textContent = "—";
      $("stat-conn-detail").textContent = "Wired vs Wi-Fi breakdown appears after your first test.";
    }
    $("wifi-caveat-box").classList.toggle("hidden", !s14.wifi_warning);

    // Card 3: Complaint Readiness
    const minTests = cfg.min_tests || 200;
    $("stat-test-progress").textContent = `${s14.total_tests} / ${minTests}`;
    $("stat-readiness-detail").textContent =
      `${s14.window_days}-day window • ${cfg.threshold_percent || 80}% speed threshold`;

    const readinessPill = $("stat-readiness-pill");
    if (s14.should_complain) {
      readinessPill.textContent = "Ready to Complain";
      readinessPill.className = "pill pill-danger";
    } else if (s14.total_tests < minTests) {
      readinessPill.textContent = "Gathering Data";
      readinessPill.className = "pill pill-info";
    } else {
      readinessPill.textContent = "Healthy";
      readinessPill.className = "pill pill-success";
    }

    const reasonsList = $("stat-reasons-list");
    reasonsList.innerHTML = "";
    (s14.reasons || []).forEach((reason) => {
      const li = document.createElement("li");
      li.textContent = reason;
      reasonsList.appendChild(li);
    });

    // Last test caption
    $("last-test-caption").textContent = s14.last_test_at
      ? `Last completed test: ${formatDateTime(s14.last_test_at)}`
      : "No completed speed tests yet.";

    // Weekly highlights
    $("weekly-avg-down").textContent = s7.total_tests > 0 ? `${formatNum(s7.avg_download_mbps)} Mbps` : "—";
    $("weekly-avg-up").textContent = s7.total_tests > 0 ? `${formatNum(s7.avg_upload_mbps)} Mbps` : "—";
    $("weekly-tests-count").textContent = String(s7.total_tests || 0);

    // Next steps
    const nextStepsEl = $("next-steps-list");
    nextStepsEl.innerHTML = "";
    (data.next_steps || []).forEach((step) => {
      const li = document.createElement("li");
      li.textContent = step;
      nextStepsEl.appendChild(li);
    });

    // Complaint panel card
    const statusText = $("complaint-status-text");
    const openBtn = $("open-complaint-modal-btn");
    if (s14.should_complain) {
      statusText.textContent =
        "Your connection meets the fair complaint criteria. Review the pre-written polite email and attached CSV log before sending.";
      openBtn.textContent = "Review & Send Complaint";
      openBtn.className = "btn btn-warning";
    } else {
      statusText.textContent =
        s14.total_tests < minTests
          ? `Still gathering evidence (${s14.total_tests}/${minTests} tests in the ${s14.window_days}-day window). You can preview what a draft looks like anytime.`
          : "Your average speeds look healthy right now. You can still preview a draft if you'd like to inspect it.";
      openBtn.textContent = "Preview Draft Anyway";
      openBtn.className = "btn btn-secondary";
    }

    // Sent complaints list
    const sentList = $("sent-complaints-list");
    const sent = data.sent_complaints || [];
    sentList.innerHTML = "";
    if (!sent.length) {
      const li = document.createElement("li");
      li.className = "muted";
      li.textContent = "No complaints sent yet.";
      sentList.appendChild(li);
    } else {
      sent.slice().reverse().slice(0, 6).forEach((rec) => {
        const li = document.createElement("li");
        const when = formatDateTime(rec.sent_at || rec.timestamp);
        li.textContent = `${when} — to ${rec.to_email || "ISP"} (${rec.subject || "Speed Complaint"})`;
        sentList.appendChild(li);
      });
    }

    renderSchedule(data.schedule);
  }

  function renderRecentTests(results) {
    const tbody = $("recent-tests-body");
    $("recent-count-label").textContent = `${results.length} recorded`;
    tbody.innerHTML = "";

    if (!results.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">No speed tests recorded yet.</td></tr>';
      return;
    }

    const recent = results.slice().reverse().slice(0, 25);
    recent.forEach((r) => {
      const tr = document.createElement("tr");
      let statusBadge = '<span class="pill pill-success">Completed</span>';
      if (r.skipped) {
        if (r.skip_reason === "vpn_active") {
          statusBadge = '<span class="pill pill-warning">Skipped (VPN)</span>';
        } else if (r.skip_reason === "test_failed") {
          statusBadge = `<span class="pill pill-danger" title="${escapeHtml(r.error || "Test failed")}">Failed</span>`;
        } else {
          statusBadge = `<span class="pill pill-warning">Skipped (${r.busy_mbps ? `${escapeHtml(formatNum(r.busy_mbps))} Mbps busy` : "busy"})</span>`;
        }
      }

      tr.innerHTML = `
        <td>${escapeHtml(formatDateTime(r.timestamp))}</td>
        <td>${r.skipped ? "—" : `${escapeHtml(formatNum(r.download_mbps))} Mbps`}</td>
        <td>${r.skipped ? "—" : `${escapeHtml(formatNum(r.upload_mbps))} Mbps`}</td>
        <td>${r.skipped ? "—" : `${escapeHtml(formatNum(r.ping_ms, 0))} ms`}</td>
        <td>${connBadgeHtml(r.connection_type)}</td>
        <td>${statusBadge}</td>
      `;
      tbody.appendChild(tr);
    });
  }

  function formatShortHour(hour24) {
    const h = ((hour24 % 24) + 24) % 24;
    if (h === 0) return "12a";
    if (h < 12) return `${h}a`;
    if (h === 12) return "12p";
    return `${h - 12}p`;
  }

  function renderHourlyProfile(summary, config) {
    const section = $("hourly-profile-section");
    const container = $("hourly-bars");
    const buckets = (summary && summary.hourly_breakdown) || [];
    if (!buckets.length) {
      section.classList.add("hidden");
      container.innerHTML = "";
      return;
    }

    section.classList.remove("hidden");
    const offsetHours = -Math.round(new Date().getTimezoneOffset() / 60);
    const localBuckets = buckets
      .map((b) => ({
        localHour: (((Number(b.hour) + offsetHours) % 24) + 24) % 24,
        avgDown: Number(b.avg_download_mbps || 0),
        count: Number(b.count || 0),
      }))
      .sort((a, b) => a.localHour - b.localHour);

    const planDown = Number(config.plan_download_mbps || 0);
    const thresholdPct = Number(config.threshold_percent || 80);
    const thresholdMbps = planDown > 0 ? planDown * (thresholdPct / 100) : 0;
    const maxVal = Math.max(...localBuckets.map((b) => b.avgDown), planDown, 10);

    container.innerHTML = localBuckets
      .map((b) => {
        const pctHeight = Math.max(8, Math.round((b.avgDown / maxVal) * 100));
        let cls = "";
        if (thresholdMbps > 0) {
          cls = b.avgDown >= thresholdMbps ? "is-healthy" : "is-low";
        }
        const title = `${formatShortHour(b.localHour)}: ${formatNum(b.avgDown)} Mbps avg (${b.count} tests)`;
        return (
          `<div class="hourly-bar-col" title="${escapeHtml(title)}">` +
          `<span class="hourly-bar-speed">${escapeHtml(formatNum(b.avgDown, 0))}</span>` +
          `<div class="hourly-bar-track"><div class="hourly-bar-fill ${cls}" style="height:${pctHeight}%"></div></div>` +
          `<span class="hourly-bar-label">${escapeHtml(formatShortHour(b.localHour))}</span>` +
          `</div>`
        );
      })
      .join("");
  }

  function renderChart(results, config) {
    const svg = $("speed-chart");
    const empty = $("chart-empty");
    const tooltip = $("chart-tooltip");
    const completed = results.filter((r) => !r.skipped);

    if (!completed.length) {
      svg.classList.add("hidden");
      empty.classList.remove("hidden");
      return;
    }

    svg.classList.remove("hidden");
    empty.classList.add("hidden");

    const width = 820;
    const height = 260;
    const pad = { top: 20, right: 24, bottom: 34, left: 54 };
    const plotW = width - pad.left - pad.right;
    const plotH = height - pad.top - pad.bottom;

    const planDown = Number(config.plan_download_mbps || 0);
    const thresholdPct = Number(config.threshold_percent || 80);
    const thresholdMbps = planDown > 0 ? planDown * (thresholdPct / 100) : 0;

    const maxData = Math.max(
      ...completed.map((r) => Math.max(Number(r.download_mbps || 0), Number(r.upload_mbps || 0))),
      planDown,
      10
    );
    const yMax = Math.ceil((maxData * 1.15) / 10) * 10;

    const xFor = (idx) => {
      if (completed.length === 1) return pad.left + plotW / 2;
      return pad.left + (idx / (completed.length - 1)) * plotW;
    };
    const yFor = (val) => pad.top + plotH - (Math.max(0, val) / yMax) * plotH;

    const parts = [];

    // Grid lines
    const ticks = 4;
    for (let i = 0; i <= ticks; i++) {
      const val = (yMax / ticks) * i;
      const y = yFor(val);
      parts.push(`<line x1="${pad.left}" y1="${y}" x2="${width - pad.right}" y2="${y}" stroke="var(--chart-grid)" stroke-width="1" />`);
      parts.push(
        `<text x="${pad.left - 8}" y="${y + 4}" text-anchor="end" font-size="11" fill="var(--chart-axis)">${Math.round(val)}</text>`
      );
    }

    // Plan & Threshold reference lines (dashed lines behind data, labels above with crisp halo)
    const refLabels = [];
    if (planDown > 0) {
      const yPlan = yFor(planDown);
      parts.push(
        `<line x1="${pad.left}" y1="${yPlan}" x2="${width - pad.right}" y2="${yPlan}" stroke="#059669" stroke-width="1.6" stroke-dasharray="6 4" />`
      );
      refLabels.push(
        `<text x="${width - pad.right - 4}" y="${yPlan - 5}" text-anchor="end" font-size="11" font-weight="600" fill="#059669" paint-order="stroke" stroke="var(--chart-halo)" stroke-width="4" stroke-linejoin="round">Plan ${planDown} Mbps</text>`
      );

      const yThresh = yFor(thresholdMbps);
      parts.push(
        `<line x1="${pad.left}" y1="${yThresh}" x2="${width - pad.right}" y2="${yThresh}" stroke="#d97706" stroke-width="1.4" stroke-dasharray="4 4" />`
      );
      refLabels.push(
        `<text x="${width - pad.right - 4}" y="${yThresh - 5}" text-anchor="end" font-size="11" font-weight="600" fill="#d97706" paint-order="stroke" stroke="var(--chart-halo)" stroke-width="4" stroke-linejoin="round">${thresholdPct}% (${thresholdMbps.toFixed(0)} Mbps)</text>`
      );
    }

    // Download & upload polylines + area
    const downPoints = completed.map((r, i) => `${xFor(i).toFixed(1)},${yFor(r.download_mbps).toFixed(1)}`);
    const upPoints = completed.map((r, i) => `${xFor(i).toFixed(1)},${yFor(r.upload_mbps).toFixed(1)}`);

    if (completed.length > 1) {
      const areaPath =
        `M ${xFor(0).toFixed(1)},${(pad.top + plotH).toFixed(1)} ` +
        completed.map((r, i) => `L ${xFor(i).toFixed(1)},${yFor(r.download_mbps).toFixed(1)}`).join(" ") +
        ` L ${xFor(completed.length - 1).toFixed(1)},${(pad.top + plotH).toFixed(1)} Z`;
      parts.push(`<path d="${areaPath}" fill="rgba(37, 99, 235, 0.1)" />`);
      parts.push(`<polyline fill="none" stroke="#0ea5e9" stroke-width="2" points="${upPoints.join(" ")}" opacity="0.8" />`);
      parts.push(`<polyline fill="none" stroke="#2563eb" stroke-width="2.5" points="${downPoints.join(" ")}" />`);
    }

    // X-axis first/last date labels
    parts.push(
      `<text x="${pad.left}" y="${height - 10}" font-size="11" fill="var(--chart-axis)">${escapeHtml(formatDateTime(completed[0].timestamp))}</text>`
    );
    if (completed.length > 1) {
      parts.push(
        `<text x="${width - pad.right}" y="${height - 10}" text-anchor="end" font-size="11" fill="var(--chart-axis)">${escapeHtml(formatDateTime(completed[completed.length - 1].timestamp))}</text>`
      );
    }

    // Interactive points (subtler dots for dense histories > 60 points)
    const isDense = completed.length > 60;
    completed.forEach((r, i) => {
      const cx = xFor(i).toFixed(1);
      const cy = yFor(r.download_mbps).toFixed(1);
      if (isDense) {
        parts.push(`<circle cx="${cx}" cy="${cy}" r="1.8" fill="#2563eb" opacity="0.65" />`);
        parts.push(
          `<circle class="chart-point" data-idx="${i}" cx="${cx}" cy="${cy}" r="5.5" fill="transparent" style="cursor:pointer" />`
        );
      } else {
        parts.push(
          `<circle class="chart-point" data-idx="${i}" cx="${cx}" cy="${cy}" r="${completed.length > 30 ? 3.5 : 5}" fill="#2563eb" stroke="var(--chart-halo)" stroke-width="1.5" style="cursor:pointer" />`
        );
      }
    });

    // Draw plan & threshold text labels on top with crisp halo
    parts.push(...refLabels);

    svg.innerHTML = parts.join("");

    // Tooltip binding
    svg.querySelectorAll(".chart-point").forEach((dot) => {
      dot.addEventListener("mouseenter", (evt) => {
        const idx = Number(dot.dataset.idx);
        const item = completed[idx];
        const jitterBit = item.jitter_ms > 0 ? ` (jitter ${formatNum(item.jitter_ms, 0)} ms)` : "";
        tooltip.innerHTML =
          `<strong>${escapeHtml(formatDateTime(item.timestamp))}</strong><br/>` +
          `Down: ${escapeHtml(formatNum(item.download_mbps))} Mbps • Up: ${escapeHtml(formatNum(item.upload_mbps))} Mbps<br/>` +
          `Ping: ${escapeHtml(formatNum(item.ping_ms, 0))} ms${escapeHtml(jitterBit)} • ${escapeHtml(item.connection_type || "unknown")}`;
        tooltip.classList.remove("hidden");
        const rect = $("chart-container").getBoundingClientRect();
        const x = Math.min(rect.width - 210, Math.max(8, evt.clientX - rect.left + 12));
        const y = Math.max(8, evt.clientY - rect.top - 58);
        tooltip.style.left = `${x}px`;
        tooltip.style.top = `${y}px`;
      });
      dot.addEventListener("mouseleave", () => {
        tooltip.classList.add("hidden");
      });
    });
  }

  function historyUrlForRange(range) {
    if (range === "all") return "/api/history?limit=500";
    const days = Number(range || 14);
    return `/api/history?days=${days}&limit=500`;
  }

  async function refreshAll() {
    try {
      const [statusData, historyData, weeklyData] = await Promise.all([
        apiRequest("/api/status"),
        apiRequest(historyUrlForRange(state.chartRange)),
        apiRequest("/api/report/weekly"),
      ]);
      state.status = statusData;
      state.history = historyData.results || [];
      state.weeklyReport = weeklyData;

      populatePresetsAndISPs(statusData);
      fillConfigForm(statusData.config);
      renderDashboard(statusData);
      renderRecentTests(state.history);
      renderChart(state.history, statusData.config);
      renderHourlyProfile(statusData.summary_14d, statusData.config);
      $("weekly-report-text").textContent = weeklyData.text || "No report available yet.";
    } catch (err) {
      showToast(`Could not load NetUpgrader data: ${err.message}`, "error");
    }
  }

  async function handleDetectISP() {
    const btn = $("detect-isp-btn");
    const resultEl = $("detect-isp-result");
    btn.disabled = true;
    btn.textContent = "Detecting…";
    try {
      const info = await apiRequest("/api/detect-isp");
      $("cfg-provider-name").value = info.provider_name || "";
      if (info.suggested_email) {
        $("cfg-provider-email").value = info.suggested_email;
      }
      if (info.country && [...$("cfg-country").options].some((o) => o.value === info.country)) {
        $("cfg-country").value = info.country;
      }
      const loc = [info.city, info.region, info.country].filter(Boolean).join(", ");
      resultEl.textContent = `Detected: ${info.provider_name} (IP ${info.ip}${loc ? ` • ${loc}` : ""}). Confirm or edit below.`;
      resultEl.classList.remove("hidden");
      showToast(`Detected ISP: ${info.provider_name}`, "success");
    } catch (err) {
      resultEl.textContent = `Auto-detection failed: ${err.message}. You can type your ISP manually.`;
      resultEl.classList.remove("hidden");
      showToast(`ISP detection failed: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Auto-Detect My ISP";
    }
  }

  async function handleSaveConfig(evt) {
    evt.preventDefault();
    const btn = $("save-config-btn");
    btn.disabled = true;

    const emailPayload = {
      enabled: $("cfg-email-enabled").checked,
      smtp_host: $("cfg-smtp-host").value.trim(),
      smtp_port: Number($("cfg-smtp-port").value || 587),
      use_tls: $("cfg-smtp-tls").checked,
      use_ssl: $("cfg-smtp-ssl").checked,
      username: $("cfg-email-username").value.trim(),
      from_address: $("cfg-email-from").value.trim() || $("cfg-email-username").value.trim(),
    };
    const typedPw = $("cfg-email-password").value;
    if (typedPw) {
      emailPayload.password = typedPw;
    } else if (state.hasPassword) {
      emailPayload.password = "***";
    }

    const payload = {
      provider_name: $("cfg-provider-name").value.trim(),
      provider_email: $("cfg-provider-email").value.trim(),
      plan_download_mbps: Number($("cfg-plan-download").value || 0),
      plan_upload_mbps: Number($("cfg-plan-upload").value || 0),
      country: $("cfg-country").value,
      customer_name: $("cfg-customer-name").value.trim(),
      account_number: $("cfg-account-number").value.trim(),
      skip_on_vpn: $("cfg-skip-on-vpn").checked,
      confirm_before_send: $("cfg-confirm-before-send").checked,
      weekly_report_email: $("cfg-weekly-report-email").checked,
      preferred_engine: $("cfg-preferred-engine").value,
      evaluation_days: Number($("cfg-eval-days").value || 14),
      min_tests: Number($("cfg-min-tests").value || 200),
      threshold_percent: Number($("cfg-threshold-pct").value || 80),
      busy_threshold_mbps: Number($("cfg-busy-mbps").value || 5),
      setup_complete: true,
      email: emailPayload,
    };

    try {
      await apiRequest("/api/config", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      state.settingsOpen = false;
      showToast("Settings saved!", "success");
      await refreshAll();
    } catch (err) {
      showToast(`Could not save settings: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
    }
  }

  async function handleRunTest() {
    const btn = $("run-test-btn");
    const spinner = $("run-test-spinner");
    const label = $("run-test-label");
    btn.disabled = true;
    spinner.classList.remove("hidden");
    label.textContent = "Testing connection…";

    try {
      const data = await apiRequest("/api/test", {
        method: "POST",
        body: JSON.stringify({ check_busy: false }),
      });
      const r = data.result;
      if (r.skipped) {
        showToast(`Test skipped: network was busy (${formatNum(r.busy_mbps)} Mbps).`, "info");
      } else {
        showToast(
          `Test complete: ${formatNum(r.download_mbps)} Mbps down • ${formatNum(r.upload_mbps)} Mbps up • ${formatNum(r.ping_ms, 0)} ms ping`,
          "success"
        );
      }
      await refreshAll();
    } catch (err) {
      showToast(`Speed test failed: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      spinner.classList.add("hidden");
      label.textContent = "Run Speed Test Now";
    }
  }

  async function handleToggleSchedule() {
    const btn = $("toggle-schedule-btn");
    const installed = btn.dataset.installed === "true";
    const action = installed ? "uninstall" : "install";
    btn.disabled = true;
    try {
      const res = await apiRequest("/api/schedule", {
        method: "POST",
        body: JSON.stringify({ action }),
      });
      renderSchedule(res.schedule);
      showToast(
        action === "install"
          ? "Hourly background speed checks enabled!"
          : "Hourly background speed checks disabled.",
        "success"
      );
    } catch (err) {
      showToast(`Could not update schedule: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
    }
  }

  async function handleSendWeeklyEmail() {
    const btn = $("send-weekly-email-btn");
    btn.disabled = true;
    try {
      const res = await apiRequest("/api/report/weekly/email", {
        method: "POST",
        body: JSON.stringify({ days: 7 }),
      });
      showToast(`Weekly report sent to ${res.to}!`, "success");
    } catch (err) {
      showToast(`Could not send weekly email: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
    }
  }

  async function openComplaintModal() {
    try {
      const data = await apiRequest("/api/complaint/draft", {
        method: "POST",
        body: JSON.stringify({}),
      });
      state.currentDraft = data.draft;
      $("modal-to-email").value = data.draft.to_email || "";
      $("modal-subject").value = data.draft.subject || "";
      $("modal-body-text").value = data.draft.body || "";
      $("modal-attachment-link").textContent = data.attachment_filename || "netupgrader-speed-log.csv";

      const noteEl = $("modal-criteria-note");
      if (!data.should_complain) {
        noteEl.textContent =
          "Note: Your 14-day fairness criteria have not all been triggered yet (" +
          (data.reasons || []).join("; ") +
          "). You can review the draft or wait until more tests are collected.";
        noteEl.classList.remove("hidden");
      } else {
        noteEl.classList.add("hidden");
      }

      const checkbox = $("modal-confirm-checkbox");
      checkbox.checked = false;
      updateModalSendButton();
      updateMailtoLink();

      $("complaint-modal").classList.remove("hidden");
    } catch (err) {
      showToast(`Could not prepare complaint draft: ${err.message}`, "error");
    }
  }

  function updateMailtoLink() {
    const link = $("mailto-complaint-btn");
    if (!link) return;
    const to = encodeURIComponent($("modal-to-email").value.trim());
    const subject = encodeURIComponent($("modal-subject").value.trim());
    const body = encodeURIComponent($("modal-body-text").value);
    link.href = `mailto:${to}?subject=${subject}&body=${body}`;
  }

  async function handleCopyComplaint() {
    const text = [
      `To: ${$("modal-to-email").value.trim()}`,
      `Subject: ${$("modal-subject").value.trim()}`,
      "",
      $("modal-body-text").value,
    ].join("\n");
    try {
      await navigator.clipboard.writeText(text);
      showToast("Complaint email copied to clipboard! Attach the exported CSV when sending.", "success");
    } catch (_err) {
      showToast("Could not access clipboard automatically — please copy from the text box.", "info");
    }
  }

  async function handleDismissComplaint() {
    try {
      await apiRequest("/api/complaint/dismiss", { method: "POST", body: JSON.stringify({}) });
      showToast("Complaint notification dismissed.", "info");
      await refreshAll();
    } catch (err) {
      showToast(`Could not dismiss notification: ${err.message}`, "error");
    }
  }

  async function handleTestEmail() {
    const btn = $("test-email-btn");
    btn.disabled = true;
    btn.textContent = "Sending…";
    const emailPayload = {
      enabled: true,
      smtp_host: $("cfg-smtp-host").value.trim(),
      smtp_port: Number($("cfg-smtp-port").value || 587),
      use_tls: $("cfg-smtp-tls").checked,
      use_ssl: $("cfg-smtp-ssl").checked,
      username: $("cfg-email-username").value.trim(),
      from_address: $("cfg-email-from").value.trim() || $("cfg-email-username").value.trim(),
    };
    const typedPw = $("cfg-email-password").value;
    if (typedPw) {
      emailPayload.password = typedPw;
    } else if (state.hasPassword) {
      emailPayload.password = "***";
    }
    try {
      const res = await apiRequest("/api/email/test", {
        method: "POST",
        body: JSON.stringify({ email: emailPayload }),
      });
      showToast(`Test email sent to ${res.to}!`, "success");
    } catch (err) {
      showToast(`SMTP test failed: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Send Test Email";
    }
  }

  function closeComplaintModal() {
    $("complaint-modal").classList.add("hidden");
  }

  function updateModalSendButton() {
    const confirmRequired = state.status?.config?.confirm_before_send !== false;
    const checked = $("modal-confirm-checkbox").checked;
    $("confirm-send-complaint-btn").disabled = confirmRequired && !checked;
  }

  async function handleSendComplaint() {
    const btn = $("confirm-send-complaint-btn");
    btn.disabled = true;
    btn.textContent = "Sending…";

    try {
      const payload = {
        confirmed: $("modal-confirm-checkbox").checked,
        to_email: $("modal-to-email").value.trim(),
        subject: $("modal-subject").value.trim(),
        body: $("modal-body-text").value,
      };
      const res = await apiRequest("/api/complaint/send", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      closeComplaintModal();
      showToast(`Complaint email sent to ${res.record?.to_email || payload.to_email}!`, "success");
      await refreshAll();
    } catch (err) {
      showToast(`Could not send complaint: ${err.message}`, "error");
    } finally {
      btn.textContent = "Yes, Send Complaint Email";
      updateModalSendButton();
    }
  }

  function bindEvents() {
    $("theme-toggle-btn").addEventListener("click", () => {
      const order = ["auto", "light", "dark"];
      const next = order[(order.indexOf(state.theme) + 1) % order.length];
      applyTheme(next);
    });

    $("toggle-settings-btn").addEventListener("click", () => {
      state.settingsOpen = !state.settingsOpen;
      if (state.status) renderDashboard(state.status);
    });
    $("close-settings-btn").addEventListener("click", () => {
      state.settingsOpen = false;
      if (state.status) renderDashboard(state.status);
    });

    $("detect-isp-btn").addEventListener("click", handleDetectISP);
    $("config-form").addEventListener("submit", handleSaveConfig);
    $("run-test-btn").addEventListener("click", handleRunTest);
    $("toggle-schedule-btn").addEventListener("click", handleToggleSchedule);
    $("send-weekly-email-btn").addEventListener("click", handleSendWeeklyEmail);
    $("test-email-btn").addEventListener("click", handleTestEmail);
    $("banner-dismiss-complaint-btn").addEventListener("click", handleDismissComplaint);

    document.querySelectorAll(".range-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        state.chartRange = btn.dataset.range || "14";
        document.querySelectorAll(".range-btn").forEach((b) => {
          b.classList.toggle("active", b === btn);
        });
        try {
          const historyData = await apiRequest(historyUrlForRange(state.chartRange));
          state.history = historyData.results || [];
          renderRecentTests(state.history);
          if (state.status) {
            renderChart(state.history, state.status.config);
          }
        } catch (err) {
          showToast(`Could not load chart range: ${err.message}`, "error");
        }
      });
    });

    // Auto-fill support email when picking or correcting a known ISP from directory
    $("cfg-provider-name").addEventListener("change", () => {
      const val = $("cfg-provider-name").value.trim().toLowerCase();
      const dir = state.status?.isp_directory || [];
      const match = dir.find(
        (e) =>
          e.name.toLowerCase() === val ||
          (e.aliases || []).some((a) => a.toLowerCase() === val)
      );
      if (match) {
        const currentEmail = $("cfg-provider-email").value.trim().toLowerCase();
        const isDirectoryEmail = dir.some(
          (e) => e.support_email && e.support_email.toLowerCase() === currentEmail
        );
        if (match.support_email && (!currentEmail || isDirectoryEmail)) {
          $("cfg-provider-email").value = match.support_email;
        }
        if (match.country && [...$("cfg-country").options].some((o) => o.value === match.country)) {
          $("cfg-country").value = match.country;
        }
      }
    });

    // Email panel visibility & preset auto-fill
    $("cfg-email-enabled").addEventListener("change", (evt) => {
      $("email-fields-panel").classList.toggle("hidden", !evt.target.checked);
    });
    $("cfg-email-preset").addEventListener("change", (evt) => {
      const key = evt.target.value;
      const preset = state.status?.smtp_presets?.[key];
      if (preset) {
        $("cfg-smtp-host").value = preset.smtp_host || "";
        $("cfg-smtp-port").value = preset.smtp_port || 587;
        $("cfg-smtp-tls").checked = preset.use_tls !== false;
        $("cfg-smtp-ssl").checked = Boolean(preset.use_ssl);
        $("smtp-preset-note").textContent = preset.help_note || "";
      } else {
        $("smtp-preset-note").textContent = "";
      }
    });

    // Modal controls
    $("open-complaint-modal-btn").addEventListener("click", openComplaintModal);
    $("banner-review-complaint-btn").addEventListener("click", openComplaintModal);
    $("close-modal-btn").addEventListener("click", closeComplaintModal);
    $("cancel-modal-btn").addEventListener("click", closeComplaintModal);
    $("modal-confirm-checkbox").addEventListener("change", updateModalSendButton);
    $("copy-complaint-btn").addEventListener("click", handleCopyComplaint);
    $("modal-to-email").addEventListener("input", updateMailtoLink);
    $("modal-subject").addEventListener("input", updateMailtoLink);
    $("modal-body-text").addEventListener("input", updateMailtoLink);
    $("confirm-send-complaint-btn").addEventListener("click", handleSendComplaint);
    $("complaint-modal").addEventListener("click", (evt) => {
      if (evt.target === $("complaint-modal")) closeComplaintModal();
    });
    document.addEventListener("keydown", (evt) => {
      if (evt.key === "Escape" && !$("complaint-modal").classList.contains("hidden")) {
        closeComplaintModal();
      }
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    initTheme();
    bindEvents();
    refreshAll();
  });
})();
