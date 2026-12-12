import assert from "node:assert/strict";
import { comparePostOrder } from "../lib/shared/post-order.js";
import { rssModule } from "../lib/modules/rss/index.js";
import { sidebarSectionsCollection } from "../lib/modules/sidebar/sidebar-sections.collection.js";

const note = (name, date, data = {}) => ({
  fileSlug: name, filePathStem: `/${name}`, url: `/n/${name}/`,
  date: new Date(date), data: { title: name, ...data },
});
const current = note("current", "2026-12-11");
const olderCurrent = note("older-current", "2008-01-01");
const latestImport = note("latest-import", "2026-12-12", {
  wooden_zen_import: true, date: "2024-05-17", original_published_at: "2024-05-17T16:00:00Z",
});
const earlierSameDay = note("earlier-same-day", "2026-12-13", {
  wooden_zen_import: true, date: "2024-05-17", original_published_at: "2024-05-17T12:00:00Z",
});
const oldestImport = note("oldest-import", "2026-12-14", {
  wooden_zen_import: true, date: "2009-03-21", original_published_at: "2009-03-21T14:00:00Z",
});
const input = [oldestImport, earlierSameDay, olderCurrent, latestImport, current];
const expected = ["current", "older-current", "latest-import", "earlier-same-day", "oldest-import"];
assert.deepEqual([...input].sort(comparePostOrder).map((post) => post.fileSlug), expected);
assert.equal(comparePostOrder(note("tie-a", "2020-01-01"), note("tie-b", "2020-01-01")), 0);

const tiedImport = (name) => note(name, "2026-12-12", {
  wooden_zen_import: true, original_published_at: "2017-08-13T10:00:00Z",
});
assert.deepEqual([tiedImport("z"), tiedImport("a")].sort(comparePostOrder).map((post) => post.fileSlug), ["a", "z"]);
const invalidTimestamp = note("fallback", "2026-12-12", {
  wooden_zen_import: true, original_published_at: "not-a-date", date: "2015-01-01",
});
assert(comparePostOrder(latestImport, invalidTimestamp) < 0);

const collections = new Map();
rssModule.setup({ addCollection: (name, fn) => collections.set(name, fn), addFilter() {} });
const api = { getFilteredByGlob: () => [...input, note("index", "2030-01-01"), note("unreleased", "2030-01-01", { draft: true })] };
const feed = collections.get("allPosts")(api);
assert.deepEqual(feed.map((post) => post.fileSlug), expected);
// home.njk selects the first non-Now entry from this collection.
assert.equal(feed.filter((post) => post.filePathStem !== "/now")[0], current);

const sidebar = sidebarSectionsCollection({})(api).flatMap((section) => section.groups.flatMap((group) => group.tree));
assert.deepEqual(sidebar.map((post) => post.fileSlug), expected);

const writtenDate = note("written-date", "2026-12-10", { cdate: "2020-01-01" });
const otherwiseNewer = note("otherwise-newer", "2026-12-09", { cdate: "2021-01-01" });
assert(comparePostOrder(writtenDate, otherwiseNewer) < 0);
assert(comparePostOrder(writtenDate, otherwiseNewer, { preferCdate: true }) > 0);
console.log("Publication order checks passed: current posts stay first, imports use original dates and timestamps, sidebar/feed share the rule, homepage remains current.");
