// Runs ONLY on Gradescope pages (manifest match: www.gradescope.com/*) that you open yourself while logged in.
// It never sees or sends credentials and never runs on any other site.
//
// - Course page (/courses/<id>): reads the student assignments table — name, due date, submission status — and
//   sends it to the TanayOS service worker, which POSTs it to the local TanayOS API
//   (127.0.0.1:4200/api/integrations/school/gradescope/sync). Nothing goes anywhere else.
// - Dashboard (/ or /account): reads the course list (short name, title, term). For the current term's courses it
//   then loads each course page in the background with your existing session (same-origin GET, at most once every
//   20 minutes, max 12 courses, one at a time) and reads the same table, so opening Gradescope once syncs everything.
//
// Only read: page structure listed above. Never read: grades details, submissions, files, messages, other pages.
(() => {
  if (window.__tanayosGradescope) return;
  window.__tanayosGradescope = true;

  const FULL_SYNC_MIN_MS = 20 * 60 * 1000;
  const MAX_COURSES = 12;
  const FETCH_GAP_MS = 400;

  const text = (el) => (el ? el.textContent.replace(/\s+/g, " ").trim() : "");
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  function abs(href) {
    try {
      const u = new URL(href, location.origin);
      return u.origin === location.origin ? u.href : "";
    } catch {
      return "";
    }
  }

  /** Read one course page (the live document or a fetched one). */
  function parseCourse(doc, courseId) {
    const code =
      text(doc.querySelector(".courseHeader--title")) ||
      text(doc.querySelector(".sidebar--title")) ||
      (doc.title || "").split("|")[0].trim();
    const term = text(doc.querySelector(".courseHeader--term"));
    const name = text(doc.querySelector(".sidebar--subtitle")) || text(doc.querySelector(".courseHeader--subtitle"));
    const table = doc.querySelector("#assignments-student-table") || doc.querySelector("table.table");
    const assignments = [];
    if (table) {
      for (const row of table.querySelectorAll("tbody tr")) {
        const head = row.querySelector("th") || row.querySelector("td");
        if (!head) continue;
        const btn = head.querySelector("[data-assignment-id]");
        const link = head.querySelector("a[href]");
        const title = ((btn && btn.getAttribute("data-assignment-title")) || text(link) || text(head)).slice(0, 200);
        if (!title) continue;
        const href = link ? link.getAttribute("href") : "";
        const idMatch = (href || "").match(/assignments\/(\d+)/);
        const assignmentId = (btn && btn.getAttribute("data-assignment-id")) || (idMatch ? idMatch[1] : "");
        const url = href
          ? abs(href)
          : assignmentId
            ? abs(`/courses/${courseId}/assignments/${assignmentId}`)
            : "";
        // First due date that isn't the "Late Due Date".
        let dueAt = null;
        let dueText = null;
        for (const el of row.querySelectorAll(".submissionTimeChart--dueDate, time[datetime]")) {
          const t = text(el);
          if (/late/i.test(t)) continue;
          if (el.classList.contains("submissionTimeChart--releaseDate")) continue;
          dueAt = el.getAttribute("datetime");
          dueText = t.replace(/^due( date)?:?\s*/i, "");
          break;
        }
        if (!dueAt && !dueText) {
          const cell = [...row.querySelectorAll("td")].find((td) => /\bdue\b/i.test(td.textContent));
          if (cell) dueText = text(cell).replace(/^.*?due( date)?:?\s*/i, "");
        }
        const statusEl = row.querySelector(".submissionStatus") || row.querySelector("td.submissionStatus--text");
        const status = text(statusEl).slice(0, 80);
        assignments.push({
          course_id: courseId,
          course: code,
          course_name: name,
          assignment_id: assignmentId,
          title,
          due_at: dueAt,
          due_text: dueText,
          status,
          url,
        });
      }
    }
    return { course: { id: courseId, code, name, term }, assignments, hasTable: !!table };
  }

  /** Dashboard course boxes, grouped by term (first group = current term). */
  function parseDashboard(doc) {
    const groups = [];
    const termEls = doc.querySelectorAll(".courseList--term");
    const lists = doc.querySelectorAll(".courseList--coursesForTerm");
    lists.forEach((list, i) => {
      const term = text(termEls[i]);
      const courses = [];
      for (const box of list.querySelectorAll("a.courseBox[href]")) {
        const m = (box.getAttribute("href") || "").match(/\/courses\/(\d+)/);
        if (!m) continue;
        courses.push({
          id: m[1],
          code: text(box.querySelector(".courseBox--shortname")),
          name: text(box.querySelector(".courseBox--name")),
          term,
        });
      }
      if (courses.length) groups.push(courses);
    });
    return groups;
  }

  function send(payload) {
    try {
      chrome.runtime.sendMessage({ type: "gradescope-sync", payload }, () => void chrome.runtime.lastError);
    } catch {
      // extension reloaded: this page's script is orphaned until it reloads
    }
  }

  async function fullSyncAllowed() {
    try {
      const { gsFullSyncAt = 0 } = await chrome.storage.local.get("gsFullSyncAt");
      return Date.now() - gsFullSyncAt > FULL_SYNC_MIN_MS;
    } catch {
      return true;
    }
  }

  async function syncDashboard() {
    const groups = parseDashboard(document);
    if (!groups.length) return;
    const all = groups.flat();
    const current = groups[0].slice(0, MAX_COURSES);
    if (!(await fullSyncAllowed())) {
      send({ page: "dashboard", courses: all, assignments: [], complete_course_ids: [] });
      return;
    }
    try {
      await chrome.storage.local.set({ gsFullSyncAt: Date.now() });
    } catch {}
    const assignments = [];
    const complete = [];
    for (const c of current) {
      try {
        const res = await fetch(`/courses/${c.id}`, { credentials: "same-origin" });
        if (!res.ok || !res.url.startsWith(location.origin + "/courses/")) continue; // signed out → login page
        const doc = new DOMParser().parseFromString(await res.text(), "text/html");
        const parsed = parseCourse(doc, c.id);
        if (!parsed.hasTable) continue;
        for (const a of parsed.assignments) {
          a.course = a.course || c.code;
          a.course_name = a.course_name || c.name;
          assignments.push(a);
        }
        complete.push(c.id);
      } catch {
        // skip this course
      }
      await sleep(FETCH_GAP_MS);
    }
    send({ page: "dashboard", courses: all, assignments, complete_course_ids: complete });
  }

  function syncCoursePage(courseId) {
    const parsed = parseCourse(document, courseId);
    if (!parsed.hasTable) return; // instructor view / not a course page
    send({
      page: "course",
      courses: [parsed.course],
      assignments: parsed.assignments,
      complete_course_ids: [courseId],
    });
  }

  function run() {
    const path = location.pathname.replace(/\/+$/, "") || "/";
    const course = path.match(/^\/courses\/(\d+)$/);
    if (course) {
      syncCoursePage(course[1]);
    } else if (path === "/" || path === "/account") {
      void syncDashboard();
    }
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", run, { once: true });
  else run();
})();
