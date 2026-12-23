// Progressive enhancement only: every page is complete without this file.
{
  // Home news: show the latest items first, keep deep links working.
  const table = document.querySelector('.news-table[data-collapse]');
  if (table) {
    const rows = [...table.rows], keep = Number(table.dataset.collapse), rest = rows.slice(keep);
    if (rest.length) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'more-button';
      const set = open => {
        rest.forEach(row => { row.hidden = !open; });
        button.setAttribute('aria-expanded', open);
        button.textContent = open ? 'Show fewer' : `Show ${rest.length} earlier updates`;
      };
      const reveal = () => {
        const target = location.hash.length > 1 && document.getElementById(location.hash.slice(1));
        if (target && rest.includes(target)) { set(true); target.scrollIntoView(); }
      };
      button.addEventListener('click', () => set(button.getAttribute('aria-expanded') !== 'true'));
      addEventListener('hashchange', reveal);
      set(false);
      table.after(button);
      reveal();
    }
  }

  // Publications: filter by authorship.
  const papers = [...document.querySelectorAll('.publication[data-role]')];
  if (papers.length) {
    const bar = document.createElement('div');
    bar.className = 'pub-filter';
    bar.setAttribute('role', 'group');
    bar.setAttribute('aria-label', 'Filter publications by authorship');
    for (const [role, label] of [['all', 'All'], ['first', 'First author'], ['co', 'Co-author']]) {
      const count = papers.filter(paper => role === 'all' || paper.dataset.role === role).length;
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = `${label} (${count})`;
      button.setAttribute('aria-pressed', role === 'all');
      button.addEventListener('click', () => {
        bar.querySelectorAll('button').forEach(other => other.setAttribute('aria-pressed', other === button));
        papers.forEach(paper => { paper.hidden = role !== 'all' && paper.dataset.role !== role; });
        document.querySelectorAll('.publication-page .split').forEach(group => {
          group.hidden = !group.querySelector('.publication:not([hidden])');
        });
      });
      bar.append(button);
    }
    document.querySelector('.publication-page .page-title').append(bar);
  }
}
