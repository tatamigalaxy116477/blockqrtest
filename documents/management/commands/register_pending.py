from django.core.management.base import BaseCommand

from documents.models import AcademicDocument
from documents.blockchain_service import register_document


class Command(BaseCommand):
    help = (
        "Registers every document that is not yet confirmed on the blockchain "
        "(existing records from before the integration, or failed uploads)."
    )

    def handle(self, *args, **options):
        pending = AcademicDocument.objects.exclude(
            chain_status=AcademicDocument.ChainStatus.CONFIRMED
        )
        total = pending.count()
        self.stdout.write(f"{total} document(s) to register.")
        for doc in pending:
            ok, msg = register_document(doc)
            style = self.style.SUCCESS if ok else self.style.ERROR
            self.stdout.write(style(f"[{doc.pk}] {doc.title}: {msg}"))
