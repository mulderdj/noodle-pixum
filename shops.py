"""What other photo book shops ask of the files they print. Sizes are in mm, files in MB.

From the shops' own help pages, January 2027. Where a shop only shows its sizes after you
have chosen a book there, `ask` tells where to look and the numbers are a first guess.
"""
# format: pdf, or jpg for shops without an upload of whole books.
# layout: one page of paper, or two facing pages, per page of the file.
# cover:  ends = the first and last page of the file; apart = one sheet with the spine, in a
#         file of its own; none = left out.
# inner:  the bleed also runs on at the fold.
SHOPS = {
    'flexilivre': {
        'name': 'Flexilivre', 'format': 'pdf', 'layout': 'single', 'cover': 'ends',
        'inner': False, 'bleed': 0, 'coverBleed': 0, 'safe': 10, 'limit': 3000,
        'sizes': [[297, 210], [210, 297], [210, 210], [300, 300], [210, 150], [150, 210]],
        'ask': 'The first page of the file is the front cover and the last one the back. '
               'Flexilivre wants a multiple of 4 pages, and otherwise adds 2 itself.'},
    'saal': {
        'name': 'Saal Digital', 'format': 'pdf', 'layout': 'double', 'cover': 'apart',
        'inner': False, 'bleed': 3, 'coverBleed': 3, 'safe': 5, 'limit': 1000, 'sizes': [],
        'ask': 'Copy all sizes from the page “Professional Zone” on their site, for your book, '
               'paper and number of pages.'},
    'whitewall': {
        'name': 'WhiteWall', 'format': 'pdf', 'layout': 'single', 'cover': 'apart',
        'inner': False, 'bleed': 3, 'coverBleed': 10, 'safe': 5, 'limit': 1000,
        'coverLimit': 250, 'ppi': 300, 'step': 4, 'least': 28,
        'sizes': [[270, 205], [205, 270], [290, 290], [205, 205], [382, 290], [270, 356]],
        'ask': 'Copy the size of the cover from their site: it shows it after you have chosen '
               'the book, paper and number of pages.'},
    'blurb': {
        'name': 'Blurb', 'format': 'pdf', 'layout': 'single', 'cover': 'apart',
        'inner': False, 'bleed': 3.18, 'coverBleed': 3.18, 'safe': 7, 'limit': 2000,
        'coverLimit': 90, 'ppi': 300, 'sizes': [],
        'ask': 'Copy all sizes from “PDF to Book Specifications” on their site, for your book, '
               'paper and number of pages.'},
    'photobox': {
        'name': 'Photobox or Albelli', 'format': 'jpg', 'layout': 'single', 'cover': 'ends',
        'inner': False, 'bleed': 0, 'coverBleed': 0, 'safe': 5, 'limit': 100,
        'sizes': [[280, 210]],
        'ask': 'Make an empty book of this size on their site and put each picture on its page, '
               'filling it.'},
    'photoweb': {
        'name': 'Photoweb', 'format': 'jpg', 'layout': 'single', 'cover': 'ends',
        'inner': True, 'bleed': 1.5, 'coverBleed': 1.5, 'safe': 5, 'limit': 15,
        'sizes': [[280, 210]],
        'ask': 'Make an empty book of this size on their site and put each picture on its page, '
               'filling it.'},
    'own': {
        'name': 'Another printer', 'format': 'pdf', 'layout': 'single', 'cover': 'apart',
        'inner': True, 'bleed': 3, 'coverBleed': 3, 'safe': 5, 'limit': 0, 'sizes': [],
        'ask': 'Ask the printer for the sizes.'},
}
