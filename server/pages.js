'use strict';

const fs = require('node:fs');
const path = require('node:path');

/**
 * Memuat output/nav_index.json sebagai sumber metadata halaman, lalu
 * menggabungkan override dari database (judul, grup, sembunyikan).
 */
class PageCatalog {
  constructor(outputDir) {
    this.navPath = path.join(outputDir, 'nav_index.json');
    this.cached = null;
    this.cachedMtimeMs = -1;
    this.load();
  }

  load() {
    const stat = fs.statSync(this.navPath);
    if (this.cached && stat.mtimeMs === this.cachedMtimeMs) return this.cached;

    const raw = JSON.parse(fs.readFileSync(this.navPath, 'utf8'));
    const pages = Array.isArray(raw.pages) ? raw.pages : [];
    const stubIds = Array.isArray(raw.stub_ids) ? raw.stub_ids : [];
    const byId = new Map();
    for (const page of pages) byId.set(page.id, page);

    this.cached = {
      base: raw,
      pages,
      stubIds,
      byId,
      stubSet: new Set(stubIds),
    };
    this.cachedMtimeMs = stat.mtimeMs;
    return this.cached;
  }

  hasPage(pageId) {
    const data = this.load();
    return data.byId.has(pageId) || data.stubSet.has(pageId);
  }

  getBasePage(pageId) {
    return this.load().byId.get(pageId) || null;
  }

  totalPages() {
    return this.load().pages.length;
  }

  /** nav_index.json dinamis dengan override diterapkan; halaman tersembunyi dihilangkan. */
  buildNav(overrides = []) {
    const data = this.load();
    const overrideMap = new Map();
    for (const ov of overrides) overrideMap.set(ov.page_id, ov);

    const hiddenIds = new Set();
    const pages = [];
    for (const page of data.pages) {
      const ov = overrideMap.get(page.id);
      const hidden = !!(ov && ov.is_hidden);
      if (hidden) {
        hiddenIds.add(page.id);
        continue;
      }
      const merged = { ...page };
      if (ov && typeof ov.title === 'string' && ov.title.trim() !== '') merged.title = ov.title;
      if (ov && typeof ov.group_name === 'string' && ov.group_name.trim() !== '') merged.group = ov.group_name;
      pages.push(merged);
    }

    const stubIds = data.stubIds.filter((id) => !hiddenIds.has(id));
    const base = data.base;
    return {
      ...base,
      pages,
      stub_ids: stubIds,
      range: base.range ? { ...base.range, count: pages.length } : base.range,
    };
  }

  /** Daftar halaman lengkap untuk CMS (termasuk yang tersembunyi). */
  listForCms(overrides = []) {
    const data = this.load();
    const overrideMap = new Map();
    for (const ov of overrides) overrideMap.set(ov.page_id, ov);

    return data.pages.map((page) => {
      const ov = overrideMap.get(page.id);
      const title = ov && ov.title ? ov.title : page.title;
      const group = ov && ov.group_name ? ov.group_name : page.group;
      return {
        id: page.id,
        index: page.index,
        title,
        group,
        path: page.path,
        defaultTitle: page.title,
        defaultGroup: page.group,
        hidden: !!(ov && ov.is_hidden),
        hasOverride: !!ov,
        updatedAt: ov ? ov.updated_at : null,
      };
    });
  }
}

module.exports = { PageCatalog };
