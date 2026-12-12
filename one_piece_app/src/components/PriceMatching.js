import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  getImageCode, getLocalImageUrl, getProxiedImageSrcset,
  getProxiedImageUrl, tryNextCardImage,
} from '../utils/imageUtils';
import './PriceMatching.css';

const STORAGE_KEY = 'cardrush.review.v1';
const FILTERS = {
  pending: 'Needs review', missing: 'No candidates', auto: 'Automatic', manual: 'Reviewed', all: 'All products',
};

// Store only edits, alongside the value they replaced. A later build can add
// reviews without a stale browser draft silently overriding those decisions.
function loadDraft(products, decisions) {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}');
    const edits = {};
    for (const { id, candidates } of products) {
      const edit = saved[id];
      if (edit && edit.before === decisions[id] && edit.after !== decisions[id] &&
          (edit.after === null || candidates.some(c => c.stem === edit.after))) {
        edits[id] = edit;
      }
    }
    return { edits };
  } catch {
    return { edits: {}, warning: 'Cannot read this browser’s draft. Export your decisions before leaving.' };
  }
}

function exportLinks(links) {
  const file = new Blob([JSON.stringify({ links }, null, 2) + '\n'], { type: 'application/json' });
  const link = document.createElement('a');
  link.href = URL.createObjectURL(file);
  link.download = 'manual_links.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function status(product, links) {
  if (Object.hasOwn(links, product.id)) return 'manual';
  if (product.match) return 'auto';
  return product.candidates.length ? 'pending' : 'missing';
}

function CardrushImage({ image }) {
  const [failed, setFailed] = useState(false);
  if (!image) return <p>No Cardrush image available</p>;
  // Legacy numeric WebPs sometimes show a different print for the same ID.
  return (
    <a href={image} target="_blank" rel="noreferrer" aria-label="Open Cardrush image">
      {failed ? 'Image unavailable. Open the source' : (
        <img src={image} alt="Cardrush listing" loading="lazy" decoding="async" referrerPolicy="no-referrer"
          data-blur="" onLoad={e => { e.currentTarget.dataset.loaded = 'true'; }}
          onError={() => setFailed(true)} />
      )}
    </a>
  );
}

// Never substitute a listing image for a missing official candidate.
function OfficialImage({ stem, picture, thumbnail = false, onLoad }) {
  const cardId = stem + '.png';
  const proxy = thumbnail && picture;
  return (
    <img src={proxy ? getProxiedImageUrl(picture) : getLocalImageUrl(cardId)}
      srcSet={proxy ? getProxiedImageSrcset(picture) : undefined} sizes={proxy ? '60px' : undefined}
      alt={thumbnail ? '' : 'Official ' + stem}
      loading="lazy" decoding="async" referrerPolicy="no-referrer" data-blur=""
      onLoad={({ currentTarget: img }) => {
        img.dataset.loaded = 'true';
        if (onLoad && !img.src.includes('placehold.co')) onLoad(img);
      }}
      onError={({ currentTarget: img }) => {
        if (picture) {
          tryNextCardImage(img, { cardId, Picture: picture });
        } else {
          img.dataset.loaded = 'true';
          img.alt = 'Official image unavailable';
        }
      }} />
  );
}

function OfficialDetail({ stem, picture }) {
  const artist = useRef(null);
  const star = useRef(null);

  function drawDetails(img) {
    const { naturalWidth: w, naturalHeight: h } = img;
    const strip = artist.current;
    strip.width = Math.round(h * 0.5);
    strip.height = Math.round(w * 0.08);
    const ctx = strip.getContext('2d');
    ctx.translate(strip.width, 0);
    ctx.rotate(Math.PI / 2);
    ctx.drawImage(img, w - strip.height, 0, strip.height, strip.width, 0, 0, strip.height, strip.width);

    const box = star.current;
    box.width = Math.round(w * 0.193);
    box.height = Math.round(h * 0.043);
    box.getContext('2d').drawImage(img, w * 0.76, h * 0.924, box.width, box.height, 0, 0, box.width, box.height);
  }

  return (
    <figure>
      <figcaption>Official <strong>{stem}</strong></figcaption>
      <a href={getLocalImageUrl(stem + '.png')} target="_blank" rel="noreferrer" aria-label="Open official PNG">
        <OfficialImage stem={stem} picture={picture} onLoad={drawDetails} />
      </a>
      <div className="review-details">
        <div>Illustrator<canvas ref={artist} aria-label="Illustrator credit, rotated clockwise" /></div>
        <div>Star area<canvas ref={star} aria-label="Parallel star area" /></div>
      </div>
    </figure>
  );
}

function Review({ products, decisions, cardData }) {
  const pictures = useMemo(() => new Map(cardData.map(c => [getImageCode(c.Picture), c.Picture])), [cardData]);
  const [draft, setDraft] = useState(() => loadDraft(products, decisions));
  const [undo, setUndo] = useState(null);
  const [filter, setFilter] = useState('pending');
  const [query, setQuery] = useState('');
  const [position, setPosition] = useState(0);
  const [selection, setSelection] = useState(null);
  const activePrint = useRef(null);

  const links = { ...decisions };
  for (const [id, edit] of Object.entries(draft.edits)) links[id] = edit.after;
  const counts = { pending: 0, missing: 0, manual: 0, auto: 0, all: products.length };
  const search = query.trim().toLowerCase();
  const queue = products.filter(p => {
    const group = status(p, links);
    counts[group]++;
    if (filter !== 'all' && filter !== group) return false;
    return !search || [p.id, p.model, p.code, p.name, p.reason, ...p.candidates.map(c => c.stem)]
      .some(value => value?.toLowerCase().includes(search));
  });
  const product = queue[position];
  const candidates = product?.candidates || [];
  const match = product && (Object.hasOwn(links, product.id) ? links[product.id] : product.match);
  const selected = candidates.find(c => c.stem === (selection || match)) || candidates[0];

  useEffect(() => {
    const el = activePrint.current;
    if (!el) return;
    const list = el.parentElement;
    if (el.offsetTop < list.scrollTop || el.offsetTop + el.offsetHeight > list.scrollTop + list.clientHeight) {
      list.scrollTop = el.offsetTop - list.clientHeight / 2;
    }
  }, [selected]);

  function go(index) {
    setSelection(null);
    setPosition(queue.length ? (index + queue.length) % queue.length : 0);
  }

  function save(edits) {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(edits));
      setDraft({ edits });
    } catch {
      setDraft({ edits, warning: 'Browser storage unavailable. Export your decisions before leaving.' });
    }
  }

  function choose(stem) {
    const id = product.id;
    setUndo({ ...draft, filter, query, position });
    save({ ...draft.edits, [id]: { before: decisions[id], after: stem } });
    // In the pending, missing and automatic queues this product disappears.
    if (filter === 'all' || filter === 'manual') go(position + 1);
    else go(position === queue.length - 1 ? 0 : position);
  }

  function undoLast() {
    save(undo.edits);
    setFilter(undo.filter);
    setQuery(undo.query);
    setPosition(undo.position);
    setSelection(null);
    setUndo(null);
  }

  useEffect(() => {
    function shortcut(e) {
      if (e.repeat || e.altKey || e.metaKey || e.ctrlKey || e.target.closest?.('input, select, textarea')) return;
      if (e.key === 'u' && undo) undoLast();
      if (!product) return;
      if (e.key === 'j') go(position + 1);
      if (e.key === 'k') go(position - 1);
      if (e.key === 'x') choose(null);
      if (e.key === 'c' && selected) choose(selected.stem);
      if (selected && ['ArrowLeft', 'ArrowRight'].includes(e.key)) {
        e.preventDefault();
        const index = candidates.indexOf(selected) + (e.key === 'ArrowLeft' ? -1 : 1);
        setSelection(candidates[(index + candidates.length) % candidates.length].stem);
      }
    }
    window.addEventListener('keydown', shortcut);
    return () => window.removeEventListener('keydown', shortcut);
  });

  const group = product && status(product, links);
  return (
    <section className="review" aria-label="Price matching">
      <header className="review-heading">
        <div>
          <h1>Price matching</h1>
          <span role="status">{counts.pending} pending · {counts.manual} reviewed · {counts.all} products</span>
        </div>
        <button disabled={!undo} onClick={undoLast}>Undo</button>
        <button onClick={() => exportLinks(links)} disabled={!counts.manual}>Export decisions</button>
      </header>
      {draft.warning && <p role="alert">{draft.warning}</p>}
      <div className="review-filters">
        <select aria-label="Queue" value={filter} onChange={e => { setFilter(e.target.value); go(0); }}>
          {Object.entries(FILTERS).map(([key, label]) =>
            <option key={key} value={key}>{label} ({counts[key]})</option>)}
        </select>
        <input type="search" placeholder="Search product, code or name" aria-label="Search products"
          value={query} onChange={e => { setQuery(e.target.value); go(0); }} />
        <div>
          <button disabled={queue.length < 2} onClick={() => go(position - 1)}>Previous</button>
          <span>{product ? position + 1 : 0} / {queue.length}</span>
          <button disabled={queue.length < 2} onClick={() => go(position + 1)}>Skip</button>
        </div>
      </div>
      {!product ? (
        <p className="review-empty">{search ? 'No results. Try a different search.' : 'No products in this queue.'}</p>
      ) : (
        <article>
          <header aria-live="polite">
            <h2>{product.model || product.code || 'No code'} · {product.name} {product.rarity}</h2>
            <span>{FILTERS[group]}{match ? ' · ' + match : group === 'manual' ? ' · No match' : ''}</span>
            {group !== 'manual' && <span> · {product.reason}</span>}
          </header>
          <div className="review-layout">
            <figure>
              <figcaption>Cardrush <strong>#{product.id}</strong></figcaption>
              <CardrushImage key={product.id} image={product.image} />
            </figure>
            {selected ? (
              <>
                <OfficialDetail key={selected.stem} stem={selected.stem} picture={pictures.get(selected.stem)} />
                <aside>
                  <h3>Official prints ({candidates.length})</h3>
                  <div className="review-prints">
                    {candidates.map(({ stem, score, rarity, release }) => (
                      <button key={stem} aria-pressed={selected.stem === stem}
                        ref={selected.stem === stem ? activePrint : null}
                        onClick={() => setSelection(stem)}>
                        <OfficialImage stem={stem} picture={pictures.get(stem)} thumbnail />
                        <span>
                          {stem}
                          {(rarity || release) && <small>{[rarity, release].filter(Boolean).join(' · ')}</small>}
                          <small>{score == null ? 'Unscored' : 'Score ' + score + '/100'}</small>
                        </span>
                      </button>
                    ))}
                  </div>
                </aside>
              </>
            ) : <p>No official prints for this product. Skip it or record no match.</p>}
          </div>
          <div className="review-actions">
            <button className="review-reject" onClick={() => choose(null)}>No match</button>
            {selected && <button className="review-confirm" onClick={() => choose(selected.stem)}>Confirm {selected.stem}</button>}
          </div>
          <p className="review-keys">← → prints · K / J previous / skip · C confirm · X no match · U undo</p>
        </article>
      )}
      <p>Edits stay in this browser. Export <code>manual_links.json</code> to <code>one_piece_scripts/</code> and rebuild to apply them.</p>
    </section>
  );
}

export default function PriceMatching({ cardData = [] }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    fetch(process.env.PUBLIC_URL + '/price_review.json', { cache: 'no-cache', signal: controller.signal })
      .then(response => response.ok ? response.json() : null)
      .then(json => {
        if (!Array.isArray(json?.products) || !json.decisions) setError(true);
        else setData(json);
      })
      .catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, []);
  if (error) return <p role="alert">Could not load price_review.json. Rebuild price data or retry later.</p>;
  if (!data) return <p role="status">Loading price review…</p>;
  return <Review products={data.products} decisions={data.decisions} cardData={cardData} />;
}
