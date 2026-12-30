import { fireEvent, render, screen } from '@testing-library/react';
import PriceMatching from './PriceMatching';

const base = 'OP01-001';
const alt = base + '_p2';
const product = {
  code: base, model: base + '[OP11]', name: 'Card', rarity: 'R',
  image: 'https://files.cardrush.media/onepiece/ocha_products/1.webp',
  match: null, reason: 'Close scores',
  candidates: [{ stem: alt, score: 91, rarity: 'SP', release: 'OP11' }, { stem: base, score: 90 }],
};
const data = {
  products: [
    { ...product, id: '1' },
    { ...product, id: '2', name: 'Another', image: '' },
    { ...product, id: '3', match: alt },
    { ...product, id: '4', candidates: [] },
    { ...product, id: '5', match: base },
  ],
  decisions: { 5: base },
};

const originalFetch = global.fetch;
beforeEach(() => {
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => data });
});
afterEach(() => {
  global.fetch = originalFetch;
  localStorage.clear();
  jest.restoreAllMocks();
});

const chooseQueue = value => fireEvent.change(screen.getByLabelText('Queue'), { target: { value } });
const key = value => fireEvent.keyDown(window, { key: value });

test('reviews exact prints by listing and exports overrides, rejections and earlier decisions together', async () => {
  const createURL = jest.fn(() => 'blob:test');
  URL.createObjectURL = createURL;
  URL.revokeObjectURL = jest.fn();
  const click = jest.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  render(<PriceMatching />);
  expect(await screen.findByText('1 / 2')).toBeInTheDocument();
  expect(screen.getByText('SP · OP11')).toBeVisible();
  expect(screen.getByText('Confirm ' + alt)).toBeVisible();
  key('ArrowRight');
  fireEvent.click(screen.getByText('Confirm ' + base));
  expect(screen.getByText('No Cardrush image available')).toBeVisible();
  key('x');
  expect(screen.getByText('No products in this queue.')).toBeVisible();
  chooseQueue('auto');
  key('c');
  fireEvent.click(screen.getByText('Export decisions'));
  expect(click.mock.instances[0].download).toBe('manual_links.json');
  const reader = new FileReader();
  const text = new Promise(resolve => { reader.onload = () => resolve(reader.result); });
  reader.readAsText(createURL.mock.calls[0][0]);
  expect(JSON.parse(await text)).toEqual({ links: { 1: base, 2: null, 3: alt, 5: base } });
});

test('undo restores the reviewed product, and drafts survive a reload without replacing new server decisions', async () => {
  const { unmount: unmountFirst } = render(<PriceMatching />);
  await screen.findByText('#1');
  key('c');
  key('x');
  chooseQueue('missing');
  expect(screen.queryByText(/Confirm/)).not.toBeInTheDocument();
  key('u');
  expect(screen.getByText('#2')).toBeVisible();
  unmountFirst();
  const { unmount: unmountSecond } = render(<PriceMatching />);
  await screen.findByText('#2');
  expect(screen.getByText('1 / 1')).toBeVisible();
  unmountSecond();
  global.fetch.mockResolvedValue({ ok: true, json: async () => ({ ...data, decisions: { 1: null, 5: base } }) });
  render(<PriceMatching />);
  await screen.findByText('#2');
  chooseQueue('manual');
  expect(screen.getByText('Reviewed · No match')).toBeVisible();
});

test('includes every listing in the audit queue and does not apply shortcuts while searching', async () => {
  render(<PriceMatching />);
  await screen.findByText('#1');
  chooseQueue('all');
  expect(screen.getByText('1 / 5')).toBeVisible();
  key('j');
  expect(screen.getByText('#2')).toBeVisible();
  const search = screen.getByRole('searchbox');
  fireEvent.keyDown(search, { key: 'x' });
  fireEvent.change(search, { target: { value: 'another' } });
  expect(screen.getByText('Needs review (2)')).toBeInTheDocument();
  expect(screen.getByText('1 / 1')).toBeVisible();
});

test('draws the clockwise artist strip and star region from the selected official PNG', async () => {
  const ctx = { drawImage: jest.fn(), translate: jest.fn(), rotate: jest.fn() };
  jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(ctx);
  render(<PriceMatching />);
  const img = await screen.findByAltText('Official ' + alt);
  Object.defineProperty(img, 'naturalWidth', { value: 1000 });
  Object.defineProperty(img, 'naturalHeight', { value: 1400 });
  fireEvent.load(img);
  expect(ctx.rotate).toHaveBeenCalledWith(Math.PI / 2);
  expect(ctx.drawImage).toHaveBeenCalledWith(img, 920, 0, 80, 700, 0, 0, 80, 700);
  expect(ctx.drawImage).toHaveBeenCalledWith(img, 760, 1400 * 0.924, 193, 60, 0, 0, 193, 60);
});

test('neither side substitutes a stale listing photo when loading fails', async () => {
  render(<PriceMatching cardData={[{ Picture: 'https://www.onepiece-cardgame.com/' + alt + '.png' }]} />);
  const listing = await screen.findByAltText('Cardrush listing');
  fireEvent.error(listing);
  expect(screen.getByText(/Image unavailable/)).toHaveAttribute('href', product.image);
  expect(screen.queryByAltText('Cardrush listing')).not.toBeInTheDocument();
  const official = screen.getByAltText('Official ' + alt);
  fireEvent.error(official);
  expect(official.src).toMatch(/images\.weserv\.nl/);
  expect(official.src).toContain(alt + '.png');
});
