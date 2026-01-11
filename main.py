from __future__ import annotations
from uuid import uuid4
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Generic, TypeVar, List, Optional
from abc import ABC, abstractmethod

# ======================================================
# Domain Models
# ======================================================

class InstrumentType(Enum):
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
    contact: str
    id: str = field(default_factory=lambda: str(uuid4()))

@dataclass
class Instrument:
    user_id: str
    type: InstrumentType
    is_default: bool = False
    id: str = field(default_factory=lambda: str(uuid4()))

@dataclass
class BankInstrument(Instrument):
    account_no: str = ""
    ifsc: str = ""

@dataclass
class CardInstrument(Instrument):
    card_no: str = ""
    cvv: str = ""

@dataclass
class Transaction:
    amount: float
    sender_id: str
    receiver_id: str
    debit_instrument_id: str
    credit_instrument_id: str
    idempotency_key: str
    status: TxnStatus = TxnStatus.PENDING
    id: str = field(default_factory=lambda: str(uuid4()))

@dataclass
class LedgerEntry:
    user_id: str
    txn_id: str
    amount: float
    is_credit: bool

# ======================================================
# Repositories
# ======================================================

T = TypeVar("T")

class BaseRepository(Generic[T]):
    def __init__(self):
        self._data: Dict[str, T] = {}

    def save(self, obj: T) -> None:
        self._data[obj.id] = obj

    def get(self, id: str) -> T:
        return self._data[id]

class UserRepository(BaseRepository[User]):
    def find(self, value: str) -> User:
        for u in self._data.values():
            if u.email == value or u.contact == value:
                return u
        raise ValueError("User not found")

class BankInstrumentRepository(BaseRepository[BankInstrument]):
    def user_instruments(self, user_id: str) -> List[BankInstrument]:
        return [i for i in self._data.values() if i.user_id == user_id]

class CardInstrumentRepository(BaseRepository[CardInstrument]):
    def user_instruments(self, user_id: str) -> List[CardInstrument]:
        return [i for i in self._data.values() if i.user_id == user_id]

class TransactionRepository(BaseRepository[Transaction]):
    def __init__(self):
        super().__init__()
        self._idem_index: Dict[str, Transaction] = {}

    def save(self, txn: Transaction) -> None:
        super().save(txn)
        self._idem_index[txn.idempotency_key] = txn

    def find_by_idempotency(self, key: str) -> Optional[Transaction]:
        return self._idem_index.get(key)

# ======================================================
# Services
# ======================================================

class UserService:
    def __init__(self, repo: UserRepository):
        self.repo = repo

    def create(self, name: str, email: str, contact: str) -> User:
        user = User(name, email, contact)
        self.repo.save(user)
        return user

TInstrument = TypeVar("TInstrument", bound=Instrument)

class BaseInstrumentService(Generic[TInstrument]):
    def __init__(self, repo: BaseRepository[TInstrument]):
        self.repo: BaseRepository[TInstrument] = repo

    def _clear_default(self, user_id: str) -> None:
        for i in self.repo.user_instruments(user_id):
            i.is_default = False

    def get_default(self, user_id: str) -> TInstrument:
        for i in self.repo.user_instruments(user_id):
            if i.is_default:
                return i
        raise ValueError("No default instrument")

class BankService(BaseInstrumentService[BankInstrument]):
    def __init__(self, repo: BankInstrumentRepository):
        super().__init__(repo)

    def add(self, user_id: str, acc: str, ifsc: str, default: bool = False) -> BankInstrument:
        if default:
            self._clear_default(user_id)
        b = BankInstrument(user_id, InstrumentType.BANK, default, acc, ifsc)
        self.repo.save(b)
        return b

class CardService(BaseInstrumentService[CardInstrument]):
    def __init__(self, repo: CardInstrumentRepository):
        super().__init__(repo)

    def add(self, user_id: str, card: str, cvv: str, default: bool = False) -> CardInstrument:
        if default:
            self._clear_default(user_id)
        c = CardInstrument(user_id, InstrumentType.CARD, default, card, cvv)
        self.repo.save(c)
        return c

# ======================================================
# Factories & Strategy
# ======================================================

class InstrumentFactory:
    def __init__(self, bank: BankService, card: CardService):
        self._map: Dict[InstrumentType, BaseInstrumentService] = {
            InstrumentType.BANK: bank,
            InstrumentType.CARD: card
        }

    def get(self, inst_id: str, inst_type: InstrumentType) -> Instrument:
        return self._map[inst_type].repo.get(inst_id)

    def default_for_user(self, user_id: str) -> Instrument:
        try:
            return self._map[InstrumentType.BANK].get_default(user_id)
        except:
            return self._map[InstrumentType.CARD].get_default(user_id)

class PaymentProcessor(ABC):
    @abstractmethod
    def process(self, txn: Transaction) -> None:
        pass

class BankProcessor(PaymentProcessor):
    def process(self, txn: Transaction) -> None:
        print("Processing Bank Payment")

class CardProcessor(PaymentProcessor):
    def process(self, txn: Transaction) -> None:
        print("Processing Card Payment")

class PaymentProcessorFactory:
    def __init__(self):
        self._map: Dict[InstrumentType, PaymentProcessor] = {
            InstrumentType.BANK: BankProcessor(),
            InstrumentType.CARD: CardProcessor()
        }

    def get(self, inst_type: InstrumentType) -> PaymentProcessor:
        return self._map[inst_type]

# ======================================================
# Ledger, Transactions, Refunds
# ======================================================

class LedgerService:
    def __init__(self):
        self.entries: List[LedgerEntry] = []

    def record(self, txn: Transaction) -> None:
        self.entries.append(LedgerEntry(txn.sender_id, txn.id, txn.amount, False))
        self.entries.append(LedgerEntry(txn.receiver_id, txn.id, txn.amount, True))

    def balance(self, user_id: str) -> float:
        return sum(e.amount if e.is_credit else -e.amount
                   for e in self.entries if e.user_id == user_id)

class TransactionService:
    def __init__(self, repo: TransactionRepository, users: UserService,
                 inst_factory: InstrumentFactory, proc_factory: PaymentProcessorFactory,
                 ledger: LedgerService):
        self.repo = repo
        self.users = users
        self.inst_factory = inst_factory
        self.proc_factory = proc_factory
        self.ledger = ledger

    def pay(self, sender_id: str, receiver_lookup: str, amount: float,
            debit_id: str, debit_type: InstrumentType, key: str) -> Transaction:

        existing = self.repo.find_by_idempotency(key)
        if existing:
            return existing

        sender = self.users.repo.get(sender_id)
        receiver = self.users.repo.find(receiver_lookup)

        debit = self.inst_factory.get(debit_id, debit_type)
        credit = self.inst_factory.default_for_user(receiver.id)

        txn = Transaction(amount, sender.id, receiver.id, debit.id, credit.id, key)
        self.repo.save(txn)

        self.proc_factory.get(debit.type).process(txn)
        self.ledger.record(txn)
        txn.status = TxnStatus.SUCCESS
        return txn

class RefundService:
    def __init__(self, repo: TransactionRepository, ledger: LedgerService):
        self.repo = repo
        self.ledger = ledger

    def refund(self, txn_id: str) -> Transaction:
        txn = self.repo.get(txn_id)
        rev = Transaction(txn.amount, txn.receiver_id, txn.sender_id,
                          txn.credit_instrument_id, txn.debit_instrument_id,
                          f"refund-{txn.id}")
        self.repo.save(rev)
        self.ledger.record(rev)
        txn.status = TxnStatus.REFUNDED
        rev.status = TxnStatus.SUCCESS
        return rev

# ======================================================
# Controller
# ======================================================

class PaymentController:
    def __init__(self, txn_service: TransactionService,
                 refund_service: RefundService, ledger: LedgerService):
        self.txn_service = txn_service
        self.refund_service = refund_service
        self.ledger = ledger

    def pay(self, *args) -> Transaction:
        return self.txn_service.pay(*args)

    def refund(self, txn_id: str) -> Transaction:
        return self.refund_service.refund(txn_id)

    def balance(self, user_id: str) -> float:
        return self.ledger.balance(user_id)
  
  
if __name__ == "__main__":
    # --- Bootstrap ---
    user_repo = UserRepository()
    bank_repo = BankInstrumentRepository()
    card_repo = CardInstrumentRepository()
    txn_repo = TransactionRepository()

    user_service = UserService(user_repo)
    bank_service = BankService(bank_repo)
    card_service = CardService(card_repo)

    inst_factory = InstrumentFactory(bank_service, card_service)
    proc_factory = PaymentProcessorFactory()
    ledger = LedgerService()

    txn_service = TransactionService(txn_repo, user_service, inst_factory, proc_factory, ledger)
    refund_service = RefundService(txn_repo, ledger)
    controller = PaymentController(txn_service, refund_service, ledger)

    # --- Create Users ---
    alice = user_service.create("Alice", "alice@mail.com", "111")
    bob = user_service.create("Bob", "bob@mail.com", "222")

    # --- Add Instruments ---
    alice_bank = bank_service.add(alice.id, "12345", "IFSC1", default=True)
    alice_card = card_service.add(alice.id, "9999", "123")

    bob_card = card_service.add(bob.id, "8888", "456", default=True)

    # --- Payment ---
    txn = controller.pay(alice.id, "bob@mail.com", 500, alice_bank.id, InstrumentType.BANK, "tx-001")

    print("\nTransaction:", txn)
    print("Alice balance:", controller.balance(alice.id))
    print("Bob balance:", controller.balance(bob.id))

    # --- Refund ---
    refund_txn = controller.refund(txn.id)

    print("\nRefund:", refund_txn)
    print("Alice balance:", controller.balance(alice.id))
    print("Bob balance:", controller.balance(bob.id))
