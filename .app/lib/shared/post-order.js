// Keep current notes ahead of the imported archive without changing their dates.
function timestamp(...values) {
  for (const value of values) {
    if (value === undefined || value === null || value === "") continue;
    const time = new Date(value).getTime();
    if (Number.isFinite(time)) return time;
  }
  return 0;
}

function dateFor(post, preferCdate) {
  const data = post.data || {};
  if (data.wooden_zen_import === true) {
    return timestamp(data.original_published_at, data.date, data.cdate, post.date);
  }
  return preferCdate
    ? timestamp(data.cdate, post.date, data.date)
    : timestamp(post.date, data.date, data.cdate);
}

export function comparePostOrder(a, b, { preferCdate = false } = {}) {
  const importedA = a.data?.wooden_zen_import === true;
  const importedB = b.data?.wooden_zen_import === true;
  if (importedA !== importedB) return Number(importedA) - Number(importedB);

  const byDate = dateFor(b, preferCdate) - dateFor(a, preferCdate);
  if (byDate) return byDate;
  // Preserve existing note order for tied dates; archive ties need a stable identity.
  if (!importedA) return 0;
  const identity = (post) => String(post.filePathStem || post.fileSlug || post.url || post.data?.source_id || post.data?.title || "");
  return identity(a).localeCompare(identity(b));
}
