/* silkreel 前端：丝绸米白 + 胭脂粉步骤条 */
(function () {
  const TOKEN_KEY = "silkreel_token";
  const USER_KEY = "silkreel_user";

  function token() {
    return localStorage.getItem(TOKEN_KEY) || "";
  }

  function authHeaders() {
    const t = token();
    return t ? { Authorization: "Bearer " + t } : {};
  }

  function saveSession(data) {
    localStorage.setItem(TOKEN_KEY, data.token);
    localStorage.setItem(USER_KEY, JSON.stringify(data.user || {}));
  }

  function clearSession() {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
    window.location.href = "/login.html";
  }

  function requireAuth() {
    if (!token()) {
      window.location.href = "/login.html";
      return false;
    }
    return true;
  }

  async function api(path, options) {
    const opts = Object.assign({ headers: {} }, options || {});
    opts.headers = Object.assign({}, authHeaders(), opts.headers || {});
    if (opts.body && typeof opts.body === "object" && !(opts.body instanceof FormData)) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    const res = await fetch(path, opts);
    const text = await res.text();
    let data;
    try {
      data = text ? JSON.parse(text) : null;
    } catch (e) {
      data = { detail: text || res.statusText };
    }
    if (!res.ok) {
      const msg = (data && data.detail) || res.statusText;
      throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
    }
    return data;
  }

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach((k) => {
        if (k === "className") node.className = attrs[k];
        else if (k === "text") node.textContent = attrs[k];
        else if (k.startsWith("on") && typeof attrs[k] === "function") {
          node.addEventListener(k.slice(2).toLowerCase(), attrs[k]);
        } else node.setAttribute(k, attrs[k]);
      });
    }
    (children || []).forEach((c) => {
      if (typeof c === "string") node.appendChild(document.createTextNode(c));
      else if (c) node.appendChild(c);
    });
    return node;
  }

  function flash(container, message, kind) {
    if (!container) return;
    container.innerHTML = "";
    container.appendChild(el("div", { className: "flash " + (kind || "err"), text: message }));
  }

  function renderTable(columns, rows) {
    const table = el("table", { className: "data" });
    const thead = el("thead");
    const hr = el("tr");
    columns.forEach((c) => hr.appendChild(el("th", { text: c.label })));
    thead.appendChild(hr);
    table.appendChild(thead);
    const tbody = el("tbody");
    rows.forEach((row) => {
      const tr = el("tr");
      columns.forEach((c) => {
        const val = typeof c.render === "function" ? c.render(row) : row[c.key];
        tr.appendChild(el("td", { text: val == null ? "" : String(val) }));
      });
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    return table;
  }

  function paintUserBar() {
    const bar = document.getElementById("userbar");
    if (!bar) return;
    let user = {};
    try {
      user = JSON.parse(localStorage.getItem(USER_KEY) || "{}");
    } catch (e) {
      user = {};
    }
    bar.textContent = user.display ? user.display + "（" + user.role_code + "）" : "";
    const logout = document.getElementById("logout-btn");
    if (logout) logout.addEventListener("click", clearSession);
  }

  function paintStepbar(steps, counts) {
    const host = document.getElementById("stepbar");
    if (!host || !steps) return;
    host.innerHTML = "";
    steps.forEach((s, i) => {
      const cnt = counts && counts[i] != null ? counts[i] : 0;
      const done = cnt > 0;
      host.appendChild(
        el("div", { className: "step" + (done ? " done" : "") }, [
          el("strong", { text: s.label }),
          el("span", { text: s.hint + " · " + cnt }),
        ])
      );
    });
  }

  async function loadMetaStepbar() {
    try {
      const meta = await api("/api/meta");
      const dash = await api("/api/dashboard");
      const counts = (dash.pipeline || []).map((p) => p.count);
      paintStepbar(meta.process_steps, counts);
    } catch (e) {
      /* 首页可忽略 */
    }
  }

  async function loginPage() {
    const form = document.getElementById("login-form");
    const err = document.getElementById("login-err");
    if (!form) return;
    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(form);
      try {
        const data = await api("/api/login", {
          method: "POST",
          body: {
            login_name: fd.get("login_name"),
            password: fd.get("password"),
          },
        });
        saveSession(data);
        window.location.href = "/index.html";
      } catch (e) {
        flash(err, e.message, "err");
      }
    });
  }

  async function dashboardPage() {
    if (!requireAuth()) return;
    paintUserBar();
    const err = document.getElementById("dash-err");
    const kpi = document.getElementById("kpi-grid");
    const pipe = document.getElementById("pipeline-list");
    try {
      const data = await api("/api/dashboard");
      const meta = await api("/api/meta");
      paintStepbar(
        meta.process_steps,
        (data.pipeline || []).map((p) => p.count)
      );
      if (kpi) {
        kpi.innerHTML = "";
        const items = [
          ["锁定茧批", data.cocoon.locked],
          ["在煮场次", data.cook.open],
          ["封存曲线", data.denier.sealed],
          ["落丝筒管", data.bobbin.count],
          ["正式合格检", data.cohesion.formal_ok],
          ["在库丝绞", data.skein.in_stock],
        ];
        items.forEach(([label, num]) => {
          kpi.appendChild(
            el("div", { className: "kpi" }, [
              el("div", { className: "num", text: String(num) }),
              el("div", { className: "muted", text: label }),
            ])
          );
        });
      }
      if (pipe) {
        pipe.innerHTML = "";
        (data.pipeline || []).forEach((p) => {
          pipe.appendChild(
            el("div", { className: "card" }, [
              el("h3", { text: p.label + " · " + p.count }),
              el("p", { className: "muted", text: p.hint }),
            ])
          );
        });
      }
    } catch (e) {
      flash(err, e.message, "err");
    }
  }

  async function cocoonPage() {
    if (!requireAuth()) return;
    paintUserBar();
    loadMetaStepbar();
    const list = document.getElementById("batch-list");
    const err = document.getElementById("page-err");
    const form = document.getElementById("batch-form");
    async function reload() {
      try {
        const rows = await api("/api/batches");
        if (list) {
          list.innerHTML = "";
          list.appendChild(
            renderTable(
              [
                { key: "batch_code", label: "批号" },
                { key: "sort_grade", label: "分级" },
                { key: "net_kg", label: "净重kg" },
                {
                  key: "locked",
                  label: "锁定",
                  render: (r) => (r.locked ? "已锁" : "未锁"),
                },
              ],
              rows
            )
          );
        }
      } catch (e) {
        flash(err, e.message, "err");
      }
    }
    if (form) {
      form.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const fd = new FormData(form);
        try {
          await api("/api/batches", {
            method: "POST",
            body: {
              batch_code: fd.get("batch_code"),
              origin_hall: fd.get("origin_hall"),
              gross_kg: parseFloat(fd.get("gross_kg")),
              net_kg: parseFloat(fd.get("net_kg")),
              note: fd.get("note") || "",
            },
          });
          form.reset();
          reload();
        } catch (e) {
          flash(err, e.message, "err");
        }
      });
    }
    const lockForm = document.getElementById("lock-form");
    if (lockForm) {
      lockForm.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const id = parseInt(new FormData(lockForm).get("batch_id"), 10);
        try {
          await api("/api/batches/" + id + "/lock", { method: "POST" });
          reload();
        } catch (e) {
          flash(err, e.message, "err");
        }
      });
    }
    reload();
  }

  async function cookPage() {
    if (!requireAuth()) return;
    paintUserBar();
    loadMetaStepbar();
    const err = document.getElementById("page-err");
    const list = document.getElementById("cook-list");
    const form = document.getElementById("cook-form");
    async function reload() {
      try {
        const rows = await api("/api/cook-sessions");
        if (list) {
          list.innerHTML = "";
          const table = renderTable(
            [
              { key: "session_code", label: "场次" },
              { key: "batch_code", label: "茧批" },
              { key: "bath_lane", label: "槽列" },
              {
                key: "closed",
                label: "铜锣/收锅",
                render: (r) => (r.closed ? "已收锅（铜锣已响）" : "煮茧中（铜锣未响）"),
              },
              { key: "closed_at", label: "收锅戳" },
              { key: "op", label: "操作", render: () => "" },
            ],
            rows
          );
          // 为未收锅场次挂「敲铜锣收锅」按钮；已收锅场次不再给写口。
          table.querySelectorAll("tbody tr").forEach((tr, i) => {
            const r = rows[i];
            const cell = tr.lastElementChild;
            if (!r.closed) {
              const btn = el("button", {
                className: "btn ghost",
                type: "button",
                text: "敲铜锣·收锅",
              });
              btn.addEventListener("click", async () => {
                btn.disabled = true;
                try {
                  await api("/api/cook-sessions/" + r.id + "/close", { method: "POST" });
                  reload();
                } catch (e) {
                  flash(err, e.message, "err");
                  btn.disabled = false;
                }
              });
              cell.appendChild(btn);
            } else {
              cell.appendChild(el("span", { className: "badge ok", text: "禁再写" }));
            }
          });
          list.appendChild(table);
        }
      } catch (e) {
        flash(err, e.message, "err");
      }
    }
    if (form) {
      form.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const fd = new FormData(form);
        try {
          await api("/api/cook-sessions", {
            method: "POST",
            body: {
              session_code: fd.get("session_code"),
              batch_id: parseInt(fd.get("batch_id"), 10),
              bath_lane: fd.get("bath_lane"),
              target_cycles: parseInt(fd.get("target_cycles") || "3", 10),
              note: fd.get("note") || "",
            },
          });
          reload();
        } catch (e) {
          flash(err, e.message, "err");
        }
      });
    }
    reload();
  }

  async function denierPage() {
    if (!requireAuth()) return;
    paintUserBar();
    loadMetaStepbar();
    const err = document.getElementById("page-err");
    const list = document.getElementById("curve-list");
    async function reload() {
      try {
        const rows = await api("/api/curves");
        if (list) {
          list.innerHTML = "";
          const table = renderTable(
            [
              { key: "curve_code", label: "曲线号" },
              { key: "avg_denier", label: "均纤" },
              { key: "cv_pct", label: "不匀%" },
              { key: "point_count", label: "采样点" },
              {
                key: "gong_rung",
                label: "铜锣",
                render: (r) => (r.gong_rung ? "已响（已收锅）" : "未响（未收锅）"),
              },
              {
                key: "sealed",
                label: "封存",
                render: (r) => (r.sealed ? "已封存" : r.is_shadow ? "影子" : "草稿"),
              },
              {
                key: "sealable",
                label: "可封态",
                render: (r) => {
                  if (r.sealed) return el("span", { className: "badge ok", text: "已盖章" });
                  // 假绿防线：未收锅/影子/点不足一律亮红并给原因，绝不静默可封。
                  return r.sealable
                    ? el("span", { className: "badge ok", text: "可封（真绿）" })
                    : el("span", { className: "badge lock", text: "禁封：" + (r.seal_block_reason || "条件不足") });
                },
              },
              { key: "op", label: "操作", render: () => "" },
            ],
            rows
          );
          table.querySelectorAll("tbody tr").forEach((tr, i) => {
            const r = rows[i];
            const cell = tr.lastElementChild;
            if (r.sealed) {
              cell.appendChild(el("span", { className: "muted", text: "封存号 " + r.seal_token.slice(0, 8) }));
              return;
            }
            // 写点按钮（草稿/影子皆可补点）。
            const pointBtn = el("button", { className: "btn ghost", type: "button", text: "写一点" });
            pointBtn.addEventListener("click", async () => {
              const den = window.prompt("本点纤度（旦）", "21.2");
              if (den === null) return;
              const ten = window.prompt("本点张力（cN）", "3.1");
              if (ten === null) return;
              pointBtn.disabled = true;
              try {
                await api("/api/curves/" + r.id + "/points", {
                  method: "POST",
                  body: { denier: parseFloat(den), tension_cn: parseFloat(ten), use_stub: false },
                });
                reload();
              } catch (e) {
                flash(err, e.message, "err");
                pointBtn.disabled = false;
              }
            });
            cell.appendChild(pointBtn);
            // 正式封存按钮：只在后端口径 sealable=true 时可点；否则禁用并悬浮原因。
            const sealBtn = el("button", {
              className: "btn",
              type: "button",
              text: "盖正式封存章",
            });
            if (!r.sealable) {
              sealBtn.disabled = true;
              sealBtn.title = r.seal_block_reason || "条件不足，禁止封存";
            }
            sealBtn.addEventListener("click", async () => {
              sealBtn.disabled = true;
              try {
                await api("/api/curves/" + r.id + "/seal", { method: "POST" });
                reload();
              } catch (e) {
                flash(err, e.message, "err");
                sealBtn.disabled = false;
              }
            });
            cell.appendChild(sealBtn);
          });
          list.appendChild(table);
        }
      } catch (e) {
        flash(err, e.message, "err");
      }
    }
    const form = document.getElementById("curve-form");
    if (form) {
      form.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const fd = new FormData(form);
        try {
          await api("/api/curves", {
            method: "POST",
            body: {
              curve_code: fd.get("curve_code"),
              session_id: parseInt(fd.get("session_id"), 10),
              spindle_lane: fd.get("spindle_lane"),
              as_shadow: fd.get("as_shadow") === "1",
            },
          });
          reload();
        } catch (e) {
          flash(err, e.message, "err");
        }
      });
    }
    reload();
  }

  async function skeinPage() {
    if (!requireAuth()) return;
    paintUserBar();
    loadMetaStepbar();
    const err = document.getElementById("page-err");
    const lots = document.getElementById("lot-list");
    const ships = document.getElementById("ship-list");
    async function reload() {
      try {
        const lotRows = await api("/api/skein-lots");
        const shipRows = await api("/api/ship-manifests");
        if (lots) {
          lots.innerHTML = "";
          lots.appendChild(
            renderTable(
              [
                { key: "lot_code", label: "丝绞号" },
                { key: "warehouse_slot", label: "库位" },
                { key: "remaining_m", label: "余长m" },
                { key: "status", label: "状态" },
              ],
              lotRows
            )
          );
        }
        if (ships) {
          ships.innerHTML = "";
          ships.appendChild(
            renderTable(
              [
                { key: "manifest_code", label: "运单" },
                { key: "ship_kg", label: "出库kg" },
                { key: "deducted_m", label: "扣余m" },
                { key: "remaining_m_after", label: "剩余m" },
              ],
              shipRows
            )
          );
        }
      } catch (e) {
        flash(err, e.message, "err");
      }
    }
    reload();
  }

  async function stubsPage() {
    if (!requireAuth()) return;
    paintUserBar();
    const err = document.getElementById("page-err");
    const denierBox = document.getElementById("denier-stub");
    const bathBox = document.getElementById("bath-stub");
    async function reload() {
      try {
        const d = await api("/api/stubs/denier");
        const b = await api("/api/stubs/bath");
        if (denierBox) {
          denierBox.textContent =
            "纤度仪：" + (d.linked ? "已联机" : "空桩") + "，末读 " + (d.last_denier ?? "—");
        }
        if (bathBox) {
          bathBox.textContent =
            "槽温探针：" + (b.linked ? "已联机" : "空桩") + "，末读 " + (b.last_temp_c ?? "—") + "℃";
        }
      } catch (e) {
        flash(err, e.message, "err");
      }
    }
    const dForm = document.getElementById("denier-stub-form");
    if (dForm) {
      dForm.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const fd = new FormData(dForm);
        try {
          await api("/api/stubs/denier", {
            method: "PATCH",
            body: {
              linked: fd.get("linked") === "1",
              last_denier: parseFloat(fd.get("last_denier")),
            },
          });
          reload();
        } catch (e) {
          flash(err, e.message, "err");
        }
      });
    }
    const bForm = document.getElementById("bath-stub-form");
    if (bForm) {
      bForm.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const fd = new FormData(bForm);
        try {
          await api("/api/stubs/bath", {
            method: "PATCH",
            body: {
              linked: fd.get("linked") === "1",
              last_temp_c: parseFloat(fd.get("last_temp_c")),
            },
          });
          reload();
        } catch (e) {
          flash(err, e.message, "err");
        }
      });
    }
    reload();
  }

  function markNav() {
    const path = window.location.pathname.split("/").pop() || "";
    document.querySelectorAll(".hnav a").forEach((a) => {
      const href = a.getAttribute("href") || "";
      if (href.endsWith(path)) a.classList.add("active");
    });
  }

  const page = document.body && document.body.dataset.page;
  markNav();
  if (page === "login") loginPage();
  else if (page === "dashboard") dashboardPage();
  else if (page === "cocoon") cocoonPage();
  else if (page === "cook") cookPage();
  else if (page === "denier") denierPage();
  else if (page === "skein") skeinPage();
  else if (page === "stubs") stubsPage();
})();