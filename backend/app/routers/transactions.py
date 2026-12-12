"""
Transactions endpoints: CRUD, summary aggregation, and CSV import (preview
then confirm). The most involved router — it's the one that touches
currency conversion.
"""

import math
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, status
from sqlalchemy import case, func
from sqlalchemy.orm import Session, selectinload

from app.deps import get_current_user, get_db
from app.models import (
    Account,
    AssetTransaction,
    Category,
    Invoice,
    SavingsAllocation,
    TaxPayment,
    Transaction,
    User,
)
from app.schemas import (
    CreditOffsetCreate,
    PaginationMeta,
    SummaryGroupBy,
    TransactionCreate,
    TransactionImportConfirm,
    TransactionImportPreview,
    TransactionImportRow,
    TransactionListParams,
    TransactionListResponse,
    TransactionSummaryItem,
    TransactionSummaryParams,
    TransactionSummaryResponse,
    TransactionUpdate,
    TransferCreate,
)
from app.schemas import (
    Transaction as TransactionSchema,
)
from app.services import credits as credits_service
from app.services import csv_import as csv_import_service
from app.services import refunds as refunds_service
from app.services.credits import counts_as_income, income_counted_base, net_expense_base
from app.services.exchange_rates import ExchangeRateUnavailable, get_rate
from app.services.ownership import (
    REFUNDS_CATEGORY_NAME,
    ensure_account_open_on,
    get_or_create_misc_category,
    get_or_create_refunds_category,
    get_owned_account,
    get_owned_leaf_category,
)
from app.services.transfers import create_linked_transfer

router = APIRouter(prefix="/api/v1/transactions", tags=["transactions"])


def _validate_necessity_override(transaction_type: str, override: object) -> None:
    """
    A necessity level answers "how essential was this spend", so it only
    means anything on an expense. Income has no necessity, and a transfer
    isn't a spend at all — the planning engine's bucket queries filter
    `type = 'expense'` for exactly that reason, so an override stored on
    anything else would be silently ignored data. Reject it instead.
    """
    if override is not None and transaction_type != "expense":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="necessity_level_override can only be set on expense transactions",
        )


LinkList = list[tuple[UUID, Decimal]]


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def _validate_credit_fields(transaction_type: str, lent_amount: object, repays: bool) -> None:
    """
    `lent_amount` is the share of a spend fronted for others, so it only means
    something on an expense; a repayment is somebody paying it back, so it only
    means something on an income. Same reasoning, and same 422, as the
    necessity override.
    """
    if lent_amount is not None and transaction_type != "expense":
        raise _unprocessable("lent_amount can only be set on expense transactions")
    if repays and transaction_type != "income":
        raise _unprocessable("Only an income can repay a credit")


def _shorthand_links(expense_id: UUID, amount: Decimal, excess: Decimal | None) -> LinkList:
    """`repays_transaction_id` + `repayment_excess`: one credit, closed by the rest."""
    if excess is not None and not Decimal("0") < excess < amount:
        raise _unprocessable("The excess must be positive and smaller than the repayment")
    return [(expense_id, amount - (excess or Decimal("0")))]


def _links_from_list(repays: list[dict[str, Any]] | None, excess_given: bool) -> LinkList:
    # With an explicit split the excess is whatever the links leave of the
    # amount: accepting it as well would give two answers to one question.
    if excess_given:
        raise _unprocessable(
            "With `repays`, the excess is what the credits leave of the amount — "
            "don't send repayment_excess"
        )
    return [(link["expense_id"], link["amount"]) for link in repays or []]


def _validate_advance_fields(transaction_type: str, *, repays: bool, refunds: bool) -> None:
    """
    An advance is money for a credit that doesn't exist yet: an income, and
    neither a repayment already (it would have its credit) nor a return.
    """
    if transaction_type != "income":
        raise _unprocessable("Only an income can be an advance")
    if repays:
        raise _unprocessable(
            "An advance has no credit yet: link it to the expense instead of marking it"
        )
    if refunds:
        raise _unprocessable("A return cannot be an advance")


def _collected_invoice(db: Session, transaction_id: UUID) -> Invoice | None:
    return (
        db.query(Invoice)
        .filter(Invoice.transaction_id == transaction_id, Invoice.deleted_at.is_(None))
        .first()
    )


def _validate_repayment_extras(is_repayment: bool, excess: object, close_shortfall: object) -> None:
    """
    An excess and a write-off of the shortfall only mean something on a
    repayment, and never together: one is "more than the credits", the other
    "less than them".
    """
    if (excess is not None or close_shortfall) and not is_repayment:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="repayment_excess and close_credit_shortfall need a repayment",
        )
    if excess is not None and close_shortfall:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A repayment cannot both exceed its credit and fall short of it",
        )


def _validate_refund_fields(
    transaction_type: str, amount: Any, lent_amount: object, repays: bool
) -> None:
    """
    A return is an expense with a positive amount (see services/refunds.py), and
    the user's own money coming back: it can't front anything for others nor
    repay a credit. 422 here rather than the CHECK's 500.
    """
    if transaction_type != "expense" or amount is None or amount <= 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A return is an expense with a positive amount",
        )
    if lent_amount is not None or repays:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A return cannot front money for others or repay a credit",
        )


def _get_owned_transaction(db: Session, transaction_id: UUID, user: User) -> Transaction:
    transaction = (
        db.query(Transaction)
        .join(Account, Account.id == Transaction.account_id)
        .filter(
            Transaction.id == transaction_id,
            Account.user_id == user.id,
            Transaction.deleted_at.is_(None),
        )
        .first()
    )
    if transaction is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transaction not found")
    return transaction


def _reject_if_linked_to_asset_transaction(
    db: Session, transaction_id: UUID, changed_fields: set[str] | None = None
) -> None:
    """
    A portfolio buy/sell owns its cash-side `transfer` Transaction's
    `amount`/`date` (see routers/portfolio.py) — editing those here directly
    would let the cash movement drift out of sync with the asset transaction
    that caused it, silently corrupting net worth. `category_id`/
    `description` are free to edit here (e.g. tagging every buy/sell with an
    "Investimenti" category), since they don't feed into that math.
    `changed_fields=None` means "deleting" — always rejected, since only
    deleting the asset transaction can retire its cash movement correctly.
    """
    if changed_fields is not None and not changed_fields & {"amount", "date"}:
        return

    linked = (
        db.query(AssetTransaction)
        .filter(
            AssetTransaction.transaction_id == transaction_id,
            AssetTransaction.deleted_at.is_(None),
        )
        .first()
    )
    if linked is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This transaction's amount/date are managed by a portfolio "
            "operation — edit or delete it from Portfolio instead",
        )


def _reject_if_linked_to_flat_rate(
    db: Session, transaction_id: UUID, changed_fields: set[str] | None = None
) -> None:
    """
    Same rule as a portfolio cash leg, for the P.IVA section: an F24
    payment's leg and an income movement written by collecting an invoice
    belong to that screen, whose numbers would drift if their amount/date
    changed here. A movement merely *linked* to an invoice (an imported one)
    stays editable, but can't be deleted from under it: the invoice would
    keep reading as collected by a movement that no longer exists.
    """
    deleting = changed_fields is None
    if changed_fields is not None and not changed_fields & {"amount", "date"}:
        return

    payment = (
        db.query(TaxPayment)
        .filter(TaxPayment.transaction_id == transaction_id, TaxPayment.deleted_at.is_(None))
        .first()
    )
    if payment is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This transaction is an F24 payment — edit or delete it from Fatture instead",
        )

    invoice = (
        db.query(Invoice)
        .filter(Invoice.transaction_id == transaction_id, Invoice.deleted_at.is_(None))
        .first()
    )
    if invoice is not None and (deleting or invoice.owns_transaction):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This transaction collects the invoice to «{invoice.client}» — "
            "undo the collection from Fatture first",
        )


def _reject_amount_or_date_edit_on_a_linked_leg(
    transaction: Transaction, changed_fields: set[str]
) -> None:
    """
    The two legs of a giroconto must stay mirror images. Editing one side's
    amount or date would silently desynchronise them, so the answer is
    delete and recreate — unlike a portfolio cash leg, which has another
    screen that owns it, a plain giroconto has nowhere else to be edited.
    `category_id`/`description` stay free, as they do there. The same goes for
    the two legs of a credit settled in kind.
    """
    if transaction.counterpart_transaction_id is None and transaction.offset_transaction_id is None:
        return
    if not changed_fields & {"amount", "date"}:
        return

    what = (
        "a linked giroconto"
        if transaction.counterpart_transaction_id is not None
        else "a credit settled in kind"
    )
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=(
            f"This movement is one leg of {what} — "
            "delete it and create a new one instead of editing amount or date"
        ),
    )


def _soft_delete_with_counterpart(db: Session, transaction: Transaction) -> None:
    """
    Retire both legs together, plus any savings allocation the destination
    leg backed. Leaving the allocation behind would keep consuming the
    period's savings quota for money that was never actually moved.
    """
    now = datetime.now(UTC)
    legs = [transaction]

    # A giroconto's other leg, or the other half of a credit settled in kind.
    other_id = transaction.counterpart_transaction_id or transaction.offset_transaction_id
    if other_id is not None:
        other = db.get(Transaction, other_id)
        if other is not None and other.deleted_at is None:
            legs.append(other)

    for leg in legs:
        leg.deleted_at = now
        # Its links go with it, so retention can purge the pair together.
        credits_service.retire_links(db, leg.id)

    allocations = (
        db.query(SavingsAllocation)
        .filter(
            SavingsAllocation.transaction_id.in_([leg.id for leg in legs]),
            SavingsAllocation.deleted_at.is_(None),
        )
        .all()
    )
    for allocation in allocations:
        allocation.deleted_at = now


def _resolve_links(
    transaction: Transaction,
    update_data: dict[str, Any],
    requested: dict[str, Any],
    current: LinkList,
) -> LinkList | None:
    """
    The links a PATCH leaves the repayment with, or None when it touches
    nothing they depend on. `requested` holds `repays` / `repays_transaction_id`
    when sent; [] means "not a repayment any more".
    """
    amount = update_data.get("amount", transaction.amount)
    if "repays" in requested:
        return _links_from_list(requested["repays"], "repayment_excess" in update_data)
    if "repays_transaction_id" in requested:
        target = requested["repays_transaction_id"]
        if target is None:
            return []
        excess = update_data.get("repayment_excess", transaction.repayment_excess)
        return _shorthand_links(target, amount, excess)
    if not current:
        return None
    if set(update_data) & {"amount", "repayment_excess"}:
        if len(current) == 1:
            # One credit: it keeps closing everything but the excess, as before
            # the edit.
            excess = update_data.get("repayment_excess", transaction.repayment_excess)
            return _shorthand_links(current[0][0], amount, excess)
        if "repayment_excess" in update_data:
            raise _unprocessable(
                "This repayment closes several credits: change its split with `repays`"
            )
        # Several credits: the split stays and the excess follows the amount.
        return list(current)
    if "date" in update_data:
        return list(current)
    return None


def _apply_credit_rules(
    db: Session,
    user: User,
    transaction: Transaction,
    update_data: dict[str, Any],
    *,
    requested: dict[str, Any],
    current: LinkList,
) -> LinkList | None:
    """
    The PATCH side of services/credits.py: everything that keeps an expense
    and the repayments pointing at it consistent. Returns the repayment's new
    links when they change (applied by the caller once the row is updated).
    Mutates `update_data`: `repayment_excess` follows the links, and the
    category moves when an income becomes a repayment ("Rimborsi") or stops
    being one ("Varie").
    """
    if "repays" in requested and "repays_transaction_id" in requested:
        raise _unprocessable("Send either repays or repays_transaction_id, not both")
    _validate_credit_fields(
        transaction.type,
        update_data.get("lent_amount"),
        bool(requested.get("repays") or requested.get("repays_transaction_id")),
    )

    if update_data.get("awaiting_credit") and transaction.type != "income":
        raise _unprocessable("Only an income can be an advance")
    if transaction.type == "expense":
        _validate_repayment_extras(False, update_data.get("repayment_excess"), False)
        if not set(update_data) & {"amount", "lent_amount", "date"}:
            return None
        new_amount = update_data.get("amount", transaction.amount)
        new_lent = update_data.get("lent_amount", transaction.lent_amount)
        credits_service.ensure_expense_keeps_covering_repayments(
            db, transaction, new_amount=new_amount, new_lent_amount=new_lent
        )
        return None

    if transaction.type != "income":
        _validate_repayment_extras(False, update_data.get("repayment_excess"), False)
        return None

    if transaction.offset_transaction_id is not None and (
        requested or "repayment_excess" in update_data
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This repayment settles a credit in kind — delete it and its "
            "spend instead of pointing it elsewhere",
        )

    new_links = _resolve_links(transaction, update_data, requested, current)
    _apply_advance_flag(
        db,
        user,
        transaction,
        update_data,
        repays_after=bool(new_links if new_links is not None else current),
    )
    _validate_repayment_extras(
        bool(new_links if new_links is not None else current),
        update_data.get("repayment_excess"),
        False,
    )
    if new_links is None:
        return None

    if not new_links:
        if not current:
            return None  # "not a repayment" on a plain income: nothing to do
        # The excess was the part above the credits: with none, it goes.
        update_data["repayment_excess"] = None
        # Just released from a repayment: it is a plain income again, so it
        # leaves "Rimborsi" (which is kept out of the income base) for "Varie".
        if "category_id" not in update_data:
            category = transaction.category
            if category is None or (
                category.type == "income" and category.name == REFUNDS_CATEGORY_NAME
            ):
                update_data["category_id"] = get_or_create_misc_category(db, user, "income").id
        return []

    if not current:
        invoice = _collected_invoice(db, transaction.id)
        if invoice is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"This movement collects the invoice to «{invoice.client}» — "
                "it is not a repayment",
            )
        # Becoming a repayment files it under "Rimborsi" unless the same edit
        # picks a category.
        if "category_id" not in update_data:
            update_data["category_id"] = get_or_create_refunds_category(db, user).id

    update_data["repayment_excess"] = credits_service.validate_repayment_links(
        db,
        user,
        links=new_links,
        amount=update_data.get("amount", transaction.amount),
        currency=transaction.currency,
        exclude_id=transaction.id,
    )
    return None if new_links == current else new_links


def _apply_advance_flag(
    db: Session,
    user: User,
    transaction: Transaction,
    update_data: dict[str, Any],
    *,
    repays_after: bool,
) -> None:
    """
    PATCH of `awaiting_credit` on an income. Marking files the row under
    "Rimborsi" (it is that money, early) unless the same edit picks a category;
    unmarking a row that stays a plain income moves it out to "Varie", as
    unlinking a repayment does. Linking it to a credit clears the flag by
    itself (credits.set_links), so a request to keep it would contradict.
    """
    if "awaiting_credit" not in update_data:
        if repays_after and transaction.awaiting_credit:
            # Linked to its credit: an ordinary repayment from now on. Cleared
            # here, not only in set_links, so the row never holds an excess and
            # the flag together (the CHECK refuses that, even mid-flush).
            update_data["awaiting_credit"] = False
        return
    # Explicit null reads as "not an advance": the column is NOT NULL.
    marking = bool(update_data["awaiting_credit"])
    update_data["awaiting_credit"] = marking
    if marking and repays_after:
        raise _unprocessable(
            "An advance has no credit yet: link it to the expense instead of marking it"
        )
    if marking == transaction.awaiting_credit:
        return
    if marking:
        if transaction.offset_transaction_id is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This repayment settles a credit in kind — it cannot be an advance",
            )
        _validate_advance_fields(
            update_data.get("type", transaction.type),
            repays=repays_after,
            refunds=update_data.get("refunds_transaction_id", transaction.refunds_transaction_id)
            is not None,
        )
        invoice = _collected_invoice(db, transaction.id)
        if invoice is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"This movement collects the invoice to «{invoice.client}» — "
                "it is not an advance",
            )
        if "category_id" not in update_data:
            update_data["category_id"] = get_or_create_refunds_category(db, user).id
    elif not repays_after and "category_id" not in update_data:
        category = transaction.category
        if category is None or (
            category.type == "income" and category.name == REFUNDS_CATEGORY_NAME
        ):
            update_data["category_id"] = get_or_create_misc_category(db, user, "income").id


def _apply_refund_link(
    db: Session,
    user: User,
    transaction: Transaction,
    update_data: dict[str, Any],
    *,
    repays: bool,
) -> None:
    """
    The PATCH side of services/refunds.py. Mutates `update_data`:

    - Linking an income turns it into a return: a CSV import types every
      positive row `income`, a refund from a shop included. The row becomes an
      `expense` (amount, rate and date untouched: it stays positive) in the
      refunded expense's category unless the same edit picks one.
    - Unlinking a return turns it back into an income in "Varie": a positive
      expense pointing at nothing would read as a spend reversal of nothing.

    These are the only edits that change `type`; nothing else can, so the
    category and necessity checks downstream read the type from `update_data`.
    """
    if "refunds_transaction_id" in update_data:
        new_link = update_data["refunds_transaction_id"]
        if new_link is not None and transaction.type == "income":
            if repays or transaction.offset_transaction_id is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="This movement repays a credit — it cannot also be a return",
                )
            invoice = (
                db.query(Invoice)
                .filter(Invoice.transaction_id == transaction.id, Invoice.deleted_at.is_(None))
                .first()
            )
            if invoice is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"This movement collects the invoice to «{invoice.client}» — "
                    "it is not a return",
                )
            update_data["type"] = "expense"
            expense = db.get(Transaction, new_link)
            if "category_id" not in update_data:
                default = (
                    refunds_service.default_category_id(db, expense)
                    if expense is not None
                    else None
                )
                update_data["category_id"] = (
                    default or get_or_create_misc_category(db, user, "expense").id
                )
            if "necessity_level_override" not in update_data and expense is not None:
                update_data["necessity_level_override"] = expense.necessity_level_override
        elif new_link is None and transaction.refunds_transaction_id is not None:
            update_data["type"] = "income"
            update_data["necessity_level_override"] = None
            if "category_id" not in update_data or update_data["category_id"] is None:
                update_data["category_id"] = get_or_create_misc_category(db, user, "income").id

    target_type = update_data.get("type", transaction.type)
    link = update_data.get("refunds_transaction_id", transaction.refunds_transaction_id)
    new_amount = update_data.get("amount", transaction.amount)

    if link is not None:
        _validate_refund_fields(
            target_type,
            new_amount,
            update_data.get("lent_amount", transaction.lent_amount),
            repays,
        )
        if update_data.get("repayment_excess") is not None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="A return cannot carry a repayment excess",
            )
        if set(update_data) & {"refunds_transaction_id", "amount", "date"}:
            refunds_service.validate_refund(
                db,
                user,
                expense_id=link,
                amount=new_amount,
                currency=transaction.currency,
                on_date=update_data.get("date", transaction.date),
                exclude_id=transaction.id,
            )
    elif (
        transaction.type == "expense"
        and transaction.amount < 0
        and set(update_data) & {"amount", "lent_amount", "date"}
    ):
        refunds_service.ensure_expense_keeps_covering_refunds(
            db,
            transaction,
            new_amount=new_amount,
            new_lent_amount=update_data.get("lent_amount", transaction.lent_amount),
            new_date=update_data.get("date"),
        )


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------

@router.get("", response_model=TransactionListResponse)
def list_transactions(
    params: Annotated[TransactionListParams, Query()],
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TransactionListResponse:
    query = (
        db.query(Transaction)
        .join(Account, Account.id == Transaction.account_id)
        .filter(Account.user_id == current_user.id, Transaction.deleted_at.is_(None))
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

    total_items = query.count()
    rows = (
        query.options(selectinload(Transaction.counterpart))
        .order_by(Transaction.date.desc())
        .offset((params.page - 1) * params.page_size)
        .limit(params.page_size)
        .all()
    )
    credits_service.attach_repaid(db, rows)

    return TransactionListResponse(
        # ORM rows; `Transaction` is a from_attributes model, so Pydantic
        # validates them on the way out.
        data=rows,  # type: ignore[arg-type]
        meta=PaginationMeta(
            page=params.page,
            page_size=params.page_size,
            total_items=total_items,
            total_pages=math.ceil(total_items / params.page_size) if total_items else 0,
        ),
    )


@router.post("", response_model=TransactionSchema, status_code=status.HTTP_201_CREATED)
def create_transaction(
    payload: TransactionCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Transaction:
    account = get_owned_account(db, payload.account_id, current_user)
    ensure_account_open_on(account, payload.date)
    _validate_necessity_override(payload.type.value, payload.necessity_level_override)
    if payload.repays and payload.repays_transaction_id is not None:
        raise _unprocessable("Send either repays or repays_transaction_id, not both")
    links: LinkList = []
    if payload.repays:
        links = _links_from_list(
            [link.model_dump() for link in payload.repays], payload.repayment_excess is not None
        )
    elif payload.repays_transaction_id is not None:
        links = _shorthand_links(
            payload.repays_transaction_id, payload.amount, payload.repayment_excess
        )
    _validate_credit_fields(payload.type.value, payload.lent_amount, bool(links))
    _validate_repayment_extras(
        bool(links), payload.repayment_excess, payload.close_credit_shortfall
    )
    if payload.awaiting_credit:
        _validate_advance_fields(
            payload.type.value,
            repays=bool(links),
            refunds=payload.refunds_transaction_id is not None,
        )
    if payload.settle_advances and (payload.type != "expense" or payload.lent_amount is None):
        raise _unprocessable("Only an expense fronted for others can take advances")
    if payload.lent_amount is not None and payload.lent_amount > abs(payload.amount):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The amount fronted for others cannot exceed the expense",
        )

    category_id = payload.category_id
    necessity_override = (
        payload.necessity_level_override.value
        if payload.necessity_level_override is not None
        else None
    )
    description = payload.description
    excess = None
    if links:
        excess = credits_service.validate_repayment_links(
            db,
            current_user,
            links=links,
            amount=payload.amount,
            currency=payload.currency,
        )
        # The excess of an explicit split is derived: check the pairing again.
        _validate_repayment_extras(True, excess, payload.close_credit_shortfall)
    if payload.refunds_transaction_id is not None:
        _validate_refund_fields(
            payload.type.value,
            payload.amount,
            payload.lent_amount,
            bool(links),
        )
        refunded = refunds_service.validate_refund(
            db,
            current_user,
            expense_id=payload.refunds_transaction_id,
            amount=payload.amount,
            currency=payload.currency,
            on_date=payload.date,
        )
        # A return nets where the spend was: same category and necessity,
        # unless the user picked otherwise.
        if not category_id:
            category_id = refunds_service.default_category_id(db, refunded)
        if necessity_override is None:
            necessity_override = refunded.necessity_level_override
        if not description:
            description = f"Reso: {refunded.description or 'spesa'}"
    if category_id:
        category_id = get_owned_leaf_category(
            db, category_id, current_user, payload.type.value
        ).id
    elif links or payload.awaiting_credit:
        # Nobody categorizes the friends paying back a dinner: it goes to
        # "Rimborsi" on its own, the way an uncategorized income goes to "Varie".
        category_id = get_or_create_refunds_category(db, current_user).id
    elif payload.type in ("expense", "income"):
        # No category given for a spend/income transaction — fall back to
        # "Varie" instead of allowing an uncategorized expense/income to
        # silently exist (transfers are exempt, see get_or_create_misc_category).
        category_id = get_or_create_misc_category(db, current_user, payload.type).id

    try:
        rate = get_rate(db, payload.currency, current_user.base_currency, payload.date)
    except ExchangeRateUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    transaction = Transaction(
        account_id=account.id,
        category_id=category_id,
        amount=payload.amount,
        currency=payload.currency,
        amount_base_currency=payload.amount * rate,
        exchange_rate=rate,
        date=payload.date,
        description=description,
        type=payload.type.value,
        source="manual",
        necessity_level_override=necessity_override,
        lent_amount=payload.lent_amount,
        repayment_excess=excess,
        awaiting_credit=payload.awaiting_credit,
        refunds_transaction_id=payload.refunds_transaction_id,
    )
    db.add(transaction)
    if links:
        credits_service.set_links(db, transaction, links)
    if payload.settle_advances:
        # Same commit: the expense and the advances that already paid it back.
        credits_service.settle_advances(db, current_user, transaction, payload.settle_advances)
    if payload.close_credit_shortfall:
        # Same commit: the repayment and the write-off of what it left open.
        credits_service.close_shortfall(
            db, current_user, transaction, category_id=payload.shortfall_category_id
        )
    db.commit()
    db.refresh(transaction)
    credits_service.attach_repaid(db, [transaction])
    return transaction


@router.post(
    "/transfers", response_model=list[TransactionSchema], status_code=status.HTTP_201_CREATED
)
def create_transfer(
    payload: TransferCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[Transaction]:
    """
    A manual giroconto: both legs, linked, in one commit. A plain
    `type: transfer` POST still exists for single-sided movements, but it
    only touches one account — moving money between two needs this.
    """
    from_account = get_owned_account(db, payload.from_account_id, current_user)
    to_account = get_owned_account(db, payload.to_account_id, current_user)
    category_id = (
        get_owned_leaf_category(db, payload.category_id, current_user, "transfer").id
        if payload.category_id
        else None
    )

    outgoing, incoming = create_linked_transfer(
        db,
        current_user,
        from_account=from_account,
        to_account=to_account,
        amount=payload.amount,
        on_date=payload.date,
        description=payload.description or "Giroconto",
        category_id=category_id,
    )
    db.commit()
    db.refresh(outgoing)
    db.refresh(incoming)
    return [outgoing, incoming]


@router.post(
    "/credit-offsets", response_model=list[TransactionSchema], status_code=status.HTTP_201_CREATED
)
def create_credit_offset(
    payload: CreditOffsetCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[Transaction]:
    """
    Settle (part of) a credit without cash: the friend paid for the user next
    time. Writes the user's own spend and the repayment closing the credit,
    linked, on one account and in one commit — [spend, repayment].
    """
    account = get_owned_account(db, payload.account_id, current_user)
    spend, repayment = credits_service.create_offset(
        db,
        current_user,
        credit_expense_id=payload.credit_transaction_id,
        account=account,
        amount=payload.amount,
        on_date=payload.date,
        description=payload.description,
        category_id=payload.category_id,
        necessity_level_override=(
            payload.necessity_level_override.value
            if payload.necessity_level_override is not None
            else None
        ),
    )
    db.commit()
    db.refresh(spend)
    db.refresh(repayment)
    credits_service.attach_repaid(db, [spend, repayment])
    return [spend, repayment]


@router.get("/summary", response_model=TransactionSummaryResponse)
def summary(
    params: Annotated[TransactionSummaryParams, Query()],
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TransactionSummaryResponse:
    """
    Aggregation done in SQL (GROUP BY), not in Python, so it stays fast as
    transaction volume grows. `group_by` controls which columns are selected
    and grouped on — month, category, or both (cross-tab).
    """
    # Default here, not on the schema field — the schema's own
    # default_factory conflicts with how FastAPI resolves query-parameter
    # models for list fields (raises a validation error instead of using
    # the factory), so None-as-default plus a fallback here is the workaround.
    group_by = params.group_by or [SummaryGroupBy.month]
    group_by_month = SummaryGroupBy.month in group_by
    group_by_category = SummaryGroupBy.category in group_by

    # Heterogeneous by construction: labels, plain columns and aggregates,
    # picked at runtime from `group_by`.
    month_col = func.to_char(Transaction.date, "YYYY-MM").label("month")
    columns: list[Any] = [
        # An expense counts only the user's own share; the part fronted for
        # others is a credit (services/credits.py).
        func.sum(
            case(
                (Transaction.type == "expense", net_expense_base()),
                (Transaction.type == "income", income_counted_base()),
                else_=Transaction.amount_base_currency,
            )
        ).label("total"),
        func.count(Transaction.id).label("count"),
    ]
    group_cols: list[Any] = []

    if group_by_month:
        columns.append(month_col)
        group_cols.append(month_col)
    if group_by_category:
        columns.extend([Category.id.label("category_id"), Category.name.label("category_name")])
        group_cols.extend([Category.id, Category.name])

    query = (
        db.query(*columns)
        .join(Account, Account.id == Transaction.account_id)
        .outerjoin(Category, Category.id == Transaction.category_id)
        .filter(
            Account.user_id == current_user.id,
            Transaction.deleted_at.is_(None),
            # A transfer (opening balance, portfolio buy/sell cash movement,
            # ...) isn't income or spend — it's money moving between the
            # user's own buckets, so it must never inflate/deflate this
            # income/expense summary. Same rule budgets.py's status query
            # already applies with its own `type == "expense"` filter.
            Transaction.type != "transfer",
            # Somebody paying back money fronted for them moves cash but is
            # neither income nor spend: the spend was netted when booked. Only
            # what they paid above the credit is income.
            counts_as_income(),
        )
    )

    if params.date_from:
        query = query.filter(Transaction.date >= params.date_from)
    if params.date_to:
        query = query.filter(Transaction.date <= params.date_to)
    if params.currency:
        query = query.filter(Transaction.currency == params.currency)

    if group_cols:
        query = query.group_by(*group_cols)

    results = query.all()

    items = [
        TransactionSummaryItem(
            month=row._mapping.get("month"),
            category_id=row._mapping.get("category_id"),
            category_name=row._mapping.get("category_name"),
            total_amount_base_currency=row._mapping["total"],
            transaction_count=row._mapping["count"],
        )
        for row in results
    ]
    return TransactionSummaryResponse(data=items)


@router.get("/open-credits", response_model=list[TransactionSchema])
def open_credits(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[Transaction]:
    """Expenses that still have money fronted for others to come back."""
    return credits_service.open_credit_expenses(db, current_user)


@router.get("/advances", response_model=list[TransactionSchema])
def advances(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[Transaction]:
    """Money received ahead of a spend fronted for others, not linked to it yet."""
    return credits_service.pending_advances(db, current_user)


@router.get("/{transaction_id}", response_model=TransactionSchema)
def get_transaction(
    transaction_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Transaction:
    transaction = _get_owned_transaction(db, transaction_id, current_user)
    credits_service.attach_repaid(db, [transaction])
    return transaction


@router.patch("/{transaction_id}", response_model=TransactionSchema)
def update_transaction(
    transaction_id: UUID,
    payload: TransactionUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Transaction:
    transaction = _get_owned_transaction(db, transaction_id, current_user)
    update_data = payload.model_dump(exclude_unset=True)
    # Write-only: acted on after the edit, never stored.
    close_shortfall = bool(update_data.pop("close_credit_shortfall", False))
    shortfall_category_id = update_data.pop("shortfall_category_id", None)
    settle_advance_ids = update_data.pop("settle_advances", None) or []
    # Not columns: the links live in their own table, applied after the row.
    requested_links: dict[str, Any] = {
        key: update_data.pop(key)
        for key in ("repays", "repays_transaction_id")
        if key in update_data
    }
    current_links = credits_service.links_of(db, [transaction.id]).get(transaction.id, [])
    if "repays" in requested_links:
        will_repay = bool(requested_links["repays"])
    elif "repays_transaction_id" in requested_links:
        will_repay = requested_links["repays_transaction_id"] is not None
    else:
        will_repay = bool(current_links)
    _reject_if_linked_to_asset_transaction(db, transaction.id, changed_fields=set(update_data))
    _reject_if_linked_to_flat_rate(db, transaction.id, changed_fields=set(update_data))
    _reject_amount_or_date_edit_on_a_linked_leg(transaction, set(update_data))
    if update_data.get("date") is not None:
        ensure_account_open_on(transaction.account, update_data["date"])

    category_given = "category_id" in update_data
    _apply_refund_link(
        db,
        current_user,
        transaction,
        update_data,
        repays=bool(current_links)
        or transaction.awaiting_credit
        or bool(update_data.get("awaiting_credit"))
        or bool(requested_links.get("repays") or requested_links.get("repays_transaction_id")),
    )
    # Only a return link changes the type (see _apply_refund_link).
    target_type = update_data.get("type", transaction.type)

    if category_given:
        if update_data["category_id"] is None:
            # Explicitly clearing the category on an expense/income transaction
            # falls back to "Varie", same rule as creation — never leave one
            # uncategorized.
            # Clearing falls back to "Varie", or to "Rimborsi" for a repayment
            # (or an advance, the same money early).
            will_await = bool(update_data.get("awaiting_credit", transaction.awaiting_credit))
            if will_repay or will_await:
                update_data["category_id"] = get_or_create_refunds_category(
                    db, current_user
                ).id
            elif target_type in ("expense", "income"):
                misc_category = get_or_create_misc_category(db, current_user, target_type)
                update_data["category_id"] = misc_category.id
        else:
            update_data["category_id"] = get_owned_leaf_category(
                db, update_data["category_id"], current_user, target_type
            ).id

    if "necessity_level_override" in update_data:
        _validate_necessity_override(target_type, update_data["necessity_level_override"])

    new_links = _apply_credit_rules(
        db,
        current_user,
        transaction,
        update_data,
        requested=requested_links,
        current=current_links,
    )

    # If amount or date changes, the frozen conversion must be recomputed —
    # otherwise amount_base_currency would silently drift out of sync.
    needs_recompute = "amount" in update_data or "date" in update_data
    for field, value in update_data.items():
        # Enum members (necessity_level_override) are stored as their string
        # value, like `type` on create.
        setattr(transaction, field, value.value if hasattr(value, "value") else value)

    # A giroconto is listed as one row, so its description and category are
    # edited once: keep the hidden leg in step, or it resurfaces stale under
    # the destination account's filter (and in a category filter).
    if transaction.counterpart is not None:
        if "description" in update_data:
            transaction.counterpart.description = transaction.description
        if "category_id" in update_data:
            transaction.counterpart.category_id = transaction.category_id

    if needs_recompute:
        try:
            rate = get_rate(db, transaction.currency, current_user.base_currency, transaction.date)
        except ExchangeRateUnavailable as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
            ) from exc
        transaction.exchange_rate = rate
        transaction.amount_base_currency = transaction.amount * rate

    if new_links is not None:
        credits_service.set_links(db, transaction, new_links)

    if settle_advance_ids:
        if transaction.type != "expense":
            raise _unprocessable("Only an expense fronted for others can take advances")
        credits_service.settle_advances(db, current_user, transaction, settle_advance_ids)

    if close_shortfall:
        _validate_repayment_extras(
            bool(new_links if new_links is not None else current_links),
            transaction.repayment_excess,
            True,
        )
        credits_service.close_shortfall(
            db, current_user, transaction, category_id=shortfall_category_id
        )

    db.commit()
    db.refresh(transaction)
    credits_service.attach_repaid(db, [transaction])
    return transaction


@router.delete("/{transaction_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_transaction(
    transaction_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    transaction = _get_owned_transaction(db, transaction_id, current_user)
    _reject_if_linked_to_asset_transaction(db, transaction.id)
    _reject_if_linked_to_flat_rate(db, transaction.id)
    if transaction.type == "expense" and credits_service.has_live_repayments(db, transaction.id):
        # The repayments would keep pointing at a spend that no longer exists:
        # they'd be neither income nor a netted spend, and the money would
        # vanish from every report.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This expense has repayments — delete them first",
        )
    if transaction.type == "expense" and refunds_service.has_live_refunds(db, transaction.id):
        # Same reason: a return pointing at nothing would read as a spend
        # reversal with no spend.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This expense has returns — delete them first",
        )
    _soft_delete_with_counterpart(db, transaction)
    db.commit()


# ---------------------------------------------------------------------------
# CSV import — two-step: upload/preview, then confirm
# ---------------------------------------------------------------------------

@router.post("/import", response_model=TransactionImportPreview)
def import_preview(
    account_id: UUID,
    file: UploadFile,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TransactionImportPreview:
    account = get_owned_account(db, account_id, current_user)

    content = csv_import_service.read_upload(file)
    preview = csv_import_service.parse_csv(db, account_id, content, closed_at=account.closed_at)

    rows = [
        TransactionImportRow(
            row_number=r.row_number,
            account_id=r.account_id,
            date=r.date,
            amount=r.amount,
            currency=r.currency,
            description=r.description,
            suggested_category_id=r.suggested_category_id,
            is_duplicate=r.is_duplicate,
            is_parsable=r.is_parsable,
            error=r.error,
        )
        for r in preview.rows
    ]
    return TransactionImportPreview(
        import_id=preview.import_id,
        rows=rows,
        total_rows=len(rows),
        parsable_rows=sum(1 for r in rows if r.is_parsable),
        duplicate_rows=sum(1 for r in rows if r.is_duplicate),
    )


@router.post("/import/confirm", response_model=list[TransactionSchema])
def import_confirm(
    payload: TransactionImportConfirm,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[Transaction]:
    preview = csv_import_service.get_preview(payload.import_id)
    if preview is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Import preview not found or expired — please re-upload the file",
        )
    get_owned_account(db, preview.account_id, current_user)

    wanted = set(payload.row_numbers)
    selected = {r.row_number: r for r in preview.rows if r.row_number in wanted}
    created: list[Transaction] = []

    for row in selected.values():
        if not row.is_parsable:
            continue  # silently skip — the frontend shouldn't have sent these anyway
        try:
            rate = get_rate(db, row.currency, current_user.base_currency, row.date)
        except ExchangeRateUnavailable:
            continue  # a partial import beats failing the whole batch on one bad row

        transaction_type = "expense" if row.amount < 0 else "income"
        # Imported rows are always expense/income (never transfer), so the
        # same "no category -> Varie" rule as manual creation applies here.
        category_id = row.suggested_category_id or get_or_create_misc_category(
            db, current_user, transaction_type
        ).id

        created.append(
            Transaction(
                account_id=row.account_id,
                category_id=category_id,
                amount=row.amount,
                currency=row.currency,
                amount_base_currency=row.amount * rate,
                exchange_rate=rate,
                date=row.date,
                description=row.description,
                type=transaction_type,
                source="import",
            )
        )

    db.add_all(created)
    db.commit()
    for t in created:
        db.refresh(t)

    csv_import_service.discard_preview(payload.import_id)
    return created