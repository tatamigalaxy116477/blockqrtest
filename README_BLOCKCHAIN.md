# Blockchain setup (BlockQR)

1. pip install -r requirements.txt
2. Deploy blockchain/DocumentRegistry.sol in Remix (Ganache: ganache --port 7545 --wallet.deterministic).
   Deploy from account (0): only the deploying wallet can register hashes.
3. cp .env.example .env and fill in CONTRACT_ADDRESS and WALLET_PRIVATE_KEY.
4. python manage.py migrate
5. python manage.py register_pending   (registers the documents already in db.sqlite3)
6. python manage.py runserver

Note: media/ was removed from this copy. Existing database records still point to the old
uploaded files and QR images, so their download links and QR images will be broken
until you put the files back or upload fresh documents.
