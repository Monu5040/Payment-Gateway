from dataclasses import dataclass, field
from uuid import uuid4
from enum import Enum
from abc import ABC, abstractmethod
from typing import TypeVar, Generic


# ===================== DOMAIN =====================

class PaymentSourceType(Enum):
    BANK = "BANK"
    CARD = "CARD"


class TxnStatus(Enum):
    PENDING = "PENDING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    REFUNDED = "REFUNDED"


@dataclass
class User:
    name: str
    email: str
    contact_no: str
    id: str = field(default_factory=lambda: str(uuid4()))


@dataclass
class PaymentSource:
    user_id: str
    type: PaymentSourceType
    is_default: bool = False
    id: str = field(default_factory=lambda: str(uuid4()))


@dataclass
class BankPaymentSource(PaymentSource):
    account_no: str = ""
    ifsc: str = ""


@dataclass
class CardPaymentSource(PaymentSource):
    card_no: str = ""
    cvv: str = ""
    expiry: str = ""


@dataclass
class Transaction:
    amount: float
    sender_id: str
    receiver_id: str
    debit_payment_source_id: str
    credit_payment_source_id: str
    idempotency_key: str
    status: TxnStatus = TxnStatus.PENDING
    id: str = field(default_factory=lambda: str(uuid4()))


@dataclass
class LedgerEntry:
    user_id: str
    txn_id: str
    amount: float
    is_credit: bool


# ===================== REPOSITORIES =====================

T = TypeVar("T")


class BaseRepository(Generic[T]):
    def __init__(self):
        self._data: dict[str, T] = {}

    def save(self, obj: T):
        self._data[obj.id] = obj

    def get(self, id: str) -> T:
        return self._data[id]

    def all(self):
        return list(self._data.values())


class UserRepository(BaseRepository[User]):
    def find(self, value: str):
        for u in self.all():
            if u.email == value or u.contact_no == value:
                return u
        raise ValueError("User not found")


class PaymentSourceRepository(BaseRepository[PaymentSource]):
    def find_by_user(self, user_id):
        return [p for p in self.all() if p.user_id == user_id]

    def find_default(self, user_id):
        for p in self.find_by_user(user_id):
            if p.is_default:
                return p
        return None


class TransactionRepository(BaseRepository[Transaction]):
    def __init__(self):
        super().__init__()
        self._idem = {}

    def save(self, txn):
        super().save(txn)
        self._idem[txn.idempotency_key] = txn

    def find_by_idempotency_key(self, key):
        return self._idem[key]


class LedgerRepository(BaseRepository[LedgerEntry]):
    pass


# ===================== PROCESSORS =====================

class PaymentProcessor(ABC):
    @abstractmethod
    def charge(self, txn): pass

    @abstractmethod
    def payout(self, user_id, amount): pass


class CardProcessor(PaymentProcessor):
    def charge(self, txn):
        print("Charging card...")

    def payout(self, user_id, amount):
        print("Payout to card...")


class BankProcessor(PaymentProcessor):
    def charge(self, txn):
        print("Debiting bank...")

    def payout(self, user_id, amount):
        print("Payout to bank...")


class ProcessorFactory:
    def __init__(self, ps_repo):
        self.ps_repo = ps_repo

    def get_processor(self, ps_id):
        ps = self.ps_repo.get(ps_id)
        return CardProcessor() if ps.type == PaymentSourceType.CARD else BankProcessor()


# ===================== SERVICES =====================

class LedgerService:
    def __init__(self, repo):
        self.repo = repo

    def record(self, txn):
        self.repo.save(LedgerEntry(txn.sender_id, txn.id, txn.amount, False))
        self.repo.save(LedgerEntry(txn.receiver_id, txn.id, txn.amount, True))


class TransactionService:
    def __init__(self, txn_repo, ps_repo, user_repo, ledger, factory):
        self.txn_repo = txn_repo
        self.ps_repo = ps_repo
        self.user_repo = user_repo
        self.ledger = ledger
        self.factory = factory

    def pay(self, sender_id, receiver_lookup, amount, debit_id, debit_type, key):
        try:
            return self.txn_repo.find_by_idempotency_key(key)
        except:
            pass

        receiver = self.user_repo.find(receiver_lookup)
        debit_ps = self.ps_repo.get(debit_id)

        if debit_ps.user_id != sender_id or debit_ps.type != debit_type:
            raise ValueError("Invalid debit source")

        credit_ps = self.ps_repo.find_default(receiver.id)
        if not credit_ps:
            raise ValueError("Receiver has no default payment source")

        txn = Transaction(amount, sender_id, receiver.id,
                          debit_ps.id, credit_ps.id, key)

        self.txn_repo.save(txn)

        try:
            self.factory.get_processor(debit_ps.id).charge(txn)
            self.ledger.record(txn)
            txn.status = TxnStatus.SUCCESS
        except:
            txn.status = TxnStatus.FAILED
            raise

        return txn


class RefundService:
    def __init__(self, txn_repo, ledger):
        self.txn_repo = txn_repo
        self.ledger = ledger

    def refund(self, txn_id):
        txn = self.txn_repo.get(txn_id)
        if txn.status != TxnStatus.SUCCESS:
            raise ValueError("Not refundable")

        refund = Transaction(txn.amount, txn.receiver_id, txn.sender_id,
                             txn.credit_payment_source_id,
                             txn.debit_payment_source_id,
                             f"refund:{txn.id}")

        self.txn_repo.save(refund)
        self.ledger.record(refund)

        txn.status = TxnStatus.REFUNDED
        refund.status = TxnStatus.SUCCESS
        return refund


class PayoutService:
    def __init__(self, ledger_repo, ps_repo, factory):
        self.ledger_repo = ledger_repo
        self.ps_repo = ps_repo
        self.factory = factory

    def balance(self, user_id):
        bal = 0
        for e in self.ledger_repo.all():
            if e.user_id == user_id:
                bal += e.amount if e.is_credit else -e.amount
        return bal

    def payout(self, user_id, amount, credit_ps_id):
        if self.balance(user_id) < amount:
            raise ValueError("Insufficient balance")

        self.factory.get_processor(credit_ps_id).payout(user_id, amount)
        self.ledger_repo.save(LedgerEntry(user_id, str(uuid4()), amount, False))
class UserService:
    def __init__(self, repo: UserRepository):
        self.repo = repo

    def create_user(self, name, email, contact_no):
        user = User(name, email, contact_no)
        self.repo.save(user)
        return user

    def find(self, value):
        return self.repo.find(value)

    def get(self, user_id):
        return self.repo.get(user_id)
        
class PaymentSourceService:
    def __init__(self, repo: PaymentSourceRepository):
        self.repo = repo

    def add_card(self, user_id, card_no, cvv, expiry, make_default=False):
        card = CardPaymentSource(user_id, PaymentSourceType.CARD, make_default,
                                 card_no, cvv, expiry)
        self.repo.save(card)
        return card

    def add_bank(self, user_id, acc_no, ifsc, make_default=False):
        bank = BankPaymentSource(user_id, PaymentSourceType.BANK, make_default,
                                 acc_no, ifsc)
        self.repo.save(bank)
        return bank

    def get_default(self, user_id):
        return self.repo.find_default(user_id)

# ===================== CONTROLLER =====================

class PaymentController:
    def __init__(
        self,
        user_service: UserService,
        ps_service: PaymentSourceService,
        txn_service: TransactionService,
        refund_service: RefundService,
        payout_service: PayoutService
    ):
        self.users = user_service
        self.ps = ps_service
        self.txns = txn_service
        self.refunds = refund_service
        self.payouts = payout_service

    def create_user(self, name, email, phone):
        return self.users.create_user(name, email, phone)

    def add_card(self, user_id, card, cvv, exp, default=False):
        return self.ps.add_card(user_id, card, cvv, exp, default)

    def add_bank(self, user_id, acc, ifsc, default=False):
        return self.ps.add_bank(user_id, acc, ifsc, default)

    def pay(self, sender_id, receiver_lookup, amount, debit_id, debit_type, key):
        return self.txns.pay(sender_id, receiver_lookup, amount, debit_id, debit_type, key)

    def refund(self, txn_id):
        return self.refunds.refund(txn_id)

    def payout(self, user_id, amount, credit_ps_id):
        return self.payouts.payout(user_id, amount, credit_ps_id)
