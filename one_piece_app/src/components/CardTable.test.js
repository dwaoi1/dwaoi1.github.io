import { fireEvent, render, screen, within } from '@testing-library/react';
import CardTable from './CardTable';

jest.mock('../firebase', () => ({ db: {} }));
jest.mock('firebase/firestore', () => ({
  doc: jest.fn(),
  onSnapshot: () => () => {},
}));

const originalFetch = global.fetch;
const data = ['P-028', 'P-028_p1', 'P-028_p2', 'OP01-051_p10'].map(code => ({
  Picture: `https://www.onepiece-cardgame.com/images/cardlist/card/${code}.png?261016`,
  Character: 'Example',
  Color: 'Blue',
}));

function point(price) {
  return { minPrice: price, maxPrice: price, count: 1 };
}

beforeEach(() => {
  const date = new Date().toISOString().slice(0, 10);
  const history = {
    'P-028': {
      cardrushImage: 'https://files.cardrush.media/base.jpg',
      history: [{ date, ...point(100), parallel: point(200) }],
    },
    'P-028_p1': {
      cardrushImage: 'https://files.cardrush.media/first.jpg',
      history: [{ date, ...point(310), sealed: point(450) }],
    },
    'OP01-051_p10': {
      history: [{ date, count: 0, minPrice: null, maxPrice: null, asia: point(560), sealedAsia: point(670), goldText: point(780) }],
    },
  };
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => history });
});

afterEach(() => {
  global.fetch = originalFetch;
});

test('each print shows only its own prices and edition filters', async () => {
  render(<CardTable data={data} />);
  fireEvent.click(screen.getByRole('button', { name: 'View price history for P-028_p1' }));
  expect(await screen.findByText('¥310', { selector: 'strong' })).toBeInTheDocument();
  expect(screen.getByRole('checkbox', { name: /Sealed/ })).toBeChecked();
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));

  fireEvent.click(screen.getByRole('button', { name: 'View price history for P-028' }));
  expect(screen.getByText('¥100', { selector: 'strong' })).toBeInTheDocument();
  expect(screen.queryByRole('checkbox', { name: /Sealed/ })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));

  fireEvent.click(screen.getByRole('button', { name: 'View price history for P-028_p2' }));
  expect(screen.getByText('No price data available for this print.')).toBeInTheDocument();
  expect(screen.queryByText(/Latest/)).not.toBeInTheDocument();
});

test('an exact print with only regional or gold-text listings still has a chart', async () => {
  render(<CardTable data={data} />);
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'OP01-051_p10' } });
  fireEvent.click(screen.getByRole('button', { name: 'View price history for OP01-051_p10' }));
  expect(await screen.findByRole('checkbox', { name: 'Opened Asia' })).toBeChecked();
  expect(screen.getByRole('checkbox', { name: 'Sealed Asia' })).toBeChecked();
  expect(screen.getByRole('checkbox', { name: /Gold text/ })).toBeChecked();
  expect(screen.queryByText(/No price data/)).not.toBeInTheDocument();
});

test('failed official images can only fall back to the same print on Cardrush', async () => {
  render(<CardTable data={data} />);
  const matched = screen.getByRole('button', { name: 'View price history for P-028_p1' });
  fireEvent.click(matched);
  expect(await screen.findByText('¥310', { selector: 'strong' })).toBeInTheDocument();
  const gridImage = within(matched).getByRole('img');
  fireEvent.error(gridImage);
  expect(gridImage).not.toHaveAttribute('srcset');
  expect(gridImage.src).toContain('/images/cards/P-028_p1.png');
  fireEvent.error(gridImage);
  expect(gridImage.src).toBe('https://files.cardrush.media/first.jpg');
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));

  fireEvent.click(screen.getByRole('button', { name: 'View price history for P-028_p2' }));
  const modalImage = within(screen.getByRole('dialog')).getByRole('img');
  fireEvent.error(modalImage);
  fireEvent.error(modalImage);
  expect(modalImage.src).toContain('https://images.weserv.nl/');
  expect(modalImage.src).toContain('P-028_p2.png');
});
