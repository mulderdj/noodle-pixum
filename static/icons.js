/* The icons of the editor, drawn as lines on a grid of 24 by 24. */
export const ICONS = {
  back: 'M15 5l-7 7 7 7',
  undo: 'M8 5L4 9l4 4M4 9h10a5 5 0 0 1 0 10H9',
  redo: 'M16 5l4 4-4 4M20 9H10a5 5 0 0 0 0 10h5',
  fill: 'M4 4h7v7H4zM14 4h6v7h-6zM4 14h7v6H4zM17 14v6M14 17h6',
  share: 'M17.5 7.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5zM6.5 14.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5zM17.5 21.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5zM8.7 10.8l6.6-4.5M8.7 13.2l6.6 4.5',
  export: 'M12 3v12M7 10l5 5 5-5M4 15v5h16v-5',
  text: 'M5 7.5v-3h14v3M12 4.5v15M9 19.5h6',
  shape: 'M4 4h16v16H4zM4 12l8-8M4 20L20 4M12 20l8-8',
  frame: 'M3 5h18v14H3zM3 5l18 14M21 5L3 19',
  layouts: 'M4 4h16v16H4zM11 4v16M11 12h9',
  suggest: 'M10 4l1.9 5.1L17 11l-5.1 1.9L10 18l-1.9-5.1L3 11l5.1-1.9zM18.5 15v6M15.5 18h6',
  pages: 'M4 4h6v7H4zM14 4h6v7h-6zM4 14h6v6H4zM14 14h6v6h-6z',
  left: 'M4 3v18M8 6h12v4H8zM8 14h7v4H8z',
  centre: 'M12 3v3M12 10v4M12 18v3M5 6h14v4H5zM8 14h8v4H8z',
  right: 'M20 3v18M4 6h12v4H4zM9 14h7v4H9z',
  top: 'M3 4h18M6 8h4v12H6zM14 8h4v7h-4z',
  middle: 'M3 12h3M10 12h4M18 12h3M6 5h4v14H6zM14 8h4v8h-4z',
  bottom: 'M3 20h18M6 4h4v12H6zM14 9h4v7h-4z',
  across: 'M4 4v16M20 4v16M9.5 8h5v8h-5z',
  down: 'M4 4h16M4 20h16M8 9.5h8v5H8z',
  front: 'M6 2.5h12M12 15V6M8.5 9.5L12 6l3.5 3.5M7 13.5L3 16l9 5 9-5-4-2.5',
  forward: 'M12 15V4M8.5 7.5L12 4l3.5 3.5M7 13l-4 2.5 9 5 9-5-4-2.5',
  backward: 'M12 9v11M8.5 16.5L12 20l3.5-3.5M7 11L3 8.5l9-5 9 5-4 2.5',
  toBack: 'M6 21.5h12M12 9v9M8.5 14.5L12 18l3.5-3.5M7 10.5L3 8l9-5 9 5-4 2.5',
  duplicate: 'M9 9h11v11H9zM15 9V4H4v11h5',
  delete: 'M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5',
  bold: 'M7 4.5h6a3.6 3.6 0 0 1 0 7.2H7zM7 11.7h7a3.9 3.9 0 0 1 0 7.8H7z',
  italic: 'M10 4.5h8M6 19.5h8M14 4.5l-4 15',
  textLeft: 'M4 6h16M4 12h10M4 18h13',
  textCenter: 'M4 6h16M7 12h10M5.5 18h13',
  textRight: 'M4 6h16M10 12h10M7 18h13',
  crop: 'M7 2v15h15M2 7h15v15',
  whole: 'M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5',
  done: 'M5 12.5l5 5L19 7',
};
const SVG = 'http://www.w3.org/2000/svg';
export function icon(name) {
  if (!ICONS[name]) throw new Error(`No icon ${name}`);
  const node = document.createElementNS(SVG, 'svg'), path = document.createElementNS(SVG, 'path');
  node.setAttribute('viewBox', '0 0 24 24');
  node.setAttribute('class', 'icon');
  node.setAttribute('aria-hidden', 'true');
  path.setAttribute('d', ICONS[name]);
  node.append(path);
  return node;
}
