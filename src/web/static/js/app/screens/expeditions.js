// Expeditions: 3 levels x 4 challenges. A challenge opens its screen with a
// goal; the screens report what happens and the challenge checks itself.
import { el } from "../../common.js";
import { BADGES, CHALLENGES, LEVELS, unlocked } from "../challenges.js";

export default {
  title: "Expeditions",
  mount(ctx) {
    const grid = el("div", { class: "levels" });
    const discovered = el("div", { class: "big-count" });
    const badges = el("ul", { class: "badges" });
    const notice = el("p", { class: "notice", role: "status" });
    let armed = false;
    const reset = el("button", { type: "button", class: "danger" }, "Reset progress");
    reset.addEventListener("click", () => {
      if (!armed) {
        armed = true;
        reset.textContent = "Press again to reset";
        setTimeout(() => { armed = false; reset.textContent = "Reset progress"; }, 3000);
        return;
      }
      armed = false;
      reset.textContent = "Reset progress";
      ctx.resetProgress();
      draw();
    });

    const next = el("div", { class: "next-up" });
    ctx.stage.append(el("div", { class: "expeditions-stage" }, el("h1", { class: "visually-hidden" }, "Expeditions"), next, grid));
    ctx.panel.append(
      notice,
      el("fieldset", { class: "group" }, el("legend", {}, "Articles discovered"), discovered),
      el("fieldset", { class: "group" }, el("legend", {}, "Badges"), badges),
      el("fieldset", { class: "group" }, el("legend", {}, "Start again"), el("p", { class: "lede" }, "Progress is saved in this browser only."), reset));

    let questions = null;
    ctx.data.questions().then((d) => { questions = d.questions; draw(); }).catch(() => draw());

    function draw() {
      const p = ctx.progress();
      if (ctx.recovered()) notice.textContent = "Saved progress was unreadable. Started fresh.";
      ctx.data.catalogue().then((c) => {
        discovered.replaceChildren(el("b", {}, String(p.discovered.length)), el("span", {}, `/ ${c.stats.articles}`),
          el("div", { class: "meter" }, el("i", { style: `width:${(p.discovered.length / c.stats.articles) * 100}%` })));
      }).catch(() => {
        discovered.replaceChildren(el("b", {}, String(p.discovered.length)), el("span", {}, "articles"));
      });
      // The next step: the first open challenge that is not done yet.
      const todo = CHALLENGES.find((c) => unlocked(c.level, p) && !p.done[c.id]);
      if (todo) {
        const q = todo.question && questions ? questions.find((x) => x.id === todo.question) : null;
        const go = el("button", { type: "button", class: "primary" }, `Start: ${todo.name} →`);
        go.addEventListener("click", () => ctx.openChallenge(todo, q ? q.question : undefined));
        next.replaceChildren(go, el("p", {}, todo.goal));
      } else next.replaceChildren(el("p", { class: "next-done" }, "All open expeditions done."));
      badges.replaceChildren(...BADGES.map((b) => el("li", { class: `badge${p.badges[b.id] ? " is-earned" : ""}` },
        el("span", { class: "badge-mark", "aria-hidden": "true" }, b.mark),
        el("span", { class: "badge-name" }, b.name, el("span", { class: "visually-hidden" }, p.badges[b.id] ? ", earned" : ", not yet")))));
      grid.replaceChildren(...LEVELS.map((level) => {
        const open = unlocked(level.n, p);
        const items = CHALLENGES.filter((c) => c.level === level.n);
        const done = items.filter((c) => p.done[c.id]).length;
        return el("section", { class: `level l${level.n}${open ? "" : " is-locked"}`, "aria-label": `Level ${level.n}, ${level.name}` },
          el("header", {}, el("h3", {}, `${level.n}. ${level.name}`), el("span", {}, open ? `${done} / 4` : "Locked")),
          el("ol", {}, ...items.map((c, i) => {
            const isDone = Boolean(p.done[c.id]);
            const q = c.question && questions ? questions.find((x) => x.id === c.question) : null;
            let status = isDone ? "Done" : open ? "Open" : "Locked";
            if (!isDone && open && c.progress) {
              const [a, b] = c.progress(p);
              status = `${a} / ${b}`;
            }
            const button = el("button", { type: "button", class: `tile-x${isDone ? " is-done" : ""}`, disabled: !open,
              "aria-describedby": `goal-${c.id}` },
              el("span", { class: "tile-num" }, String((level.n - 1) * 4 + i + 1).padStart(2, "0")),
              el("span", { class: "tile-name" }, c.name),
              el("span", { class: "tile-goal", id: `goal-${c.id}` }, c.goal),
              el("span", { class: "tile-status" }, status),
              el("span", { class: "tile-where" }, c.screen === "lab" ? "Index Lab" : c.screen[0].toUpperCase() + c.screen.slice(1)));
            button.addEventListener("click", () => ctx.openChallenge(c, q ? q.question : undefined));
            return el("li", {}, button);
          })));
      }));
    }
    draw();
    return { unmount() {}, reset() { ctx.navigate("/expeditions", { replace: true }); } };
  },
};
