"""
The movement filters of `GET /transactions`, shared with the movements report:
the list and the report must agree on what "this period, this account" means,
or a printed statement would count different rows than the screen shows.
"""

from sqlalchemy.orm import Query, Session

from app.models import Account, Transaction, User
from app.schemas import TransactionFilterParams
from app.services import credits as credits_service


def filtered_transactions_query(
    db: Session, user: User, params: TransactionFilterParams
) -> Query[Transaction]:
    query = (
        db.query(Transaction)
        .join(Account, Account.id == Transaction.account_id)
        .filter(Account.user_id == user.id, Transaction.deleted_at.is_(None))
    )

    if params.date_from:
        query = query.filter(Transaction.date >= params.date_from)
    if params.date_to:
        query = query.filter(Transaction.date <= params.date_to)
    if params.category_id:
        query = query.filter(Transaction.category_id == params.category_id)
    if params.account_id:
        query = query.filter(Transaction.account_id == params.account_id)
    if params.currency:
        query = query.filter(Transaction.currency == params.currency)
    if params.type:
        query = query.filter(Transaction.type == params.type.value)
    if params.kind:
        query = query.filter(credits_service.kind_filter(params.kind.value))
    if params.merge_transfer_legs and not params.account_id:
        # Drop the incoming leg (the positive one) of each linked pair. Done
        # in SQL rather than by the client so pagination counts stay right.
        query = query.filter(
            ~(Transaction.counterpart_transaction_id.isnot(None) & (Transaction.amount > 0))
        )
    return query
