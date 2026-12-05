"""Attended in-memory fictional return boundary. No connector or credentials."""
from dataclasses import dataclass
from hashlib import sha256
from threading import Lock
from time import monotonic


@dataclass(frozen=True)
class Assignment:
    project: str
    task: str
    revision: int
    packet_sha256: str
    request_id: str


class DraftReturn:
    def __init__(self, assignment, principal, packet, deadline):
        approved = Assignment('P3-FICTIONAL', 'BRM-FIC-001', 1,
                              'cbc4e7120b654f04cde4a4ecc246aa5b1b66c4e01424cb9b0424a773d618969f',
                              'RC2-FICTIONAL-ONE')
        if principal is None or assignment != approved:
            raise ValueError('Assignment differs from frozen decision')
        if assignment.project != 'P3-FICTIONAL' or assignment.task != 'BRM-FIC-001' or assignment.packet_sha256 != sha256(packet).hexdigest():
            raise ValueError('Unapproved packet')
        self.assignment = assignment
        self._principal = principal
        self._deadline = deadline
        self._lock = Lock()
        self._closed = False

    def revoke(self):
        with self._lock:
            self._closed = True

    def submit(self, principal, assignment, draft):
        with self._lock:
            if self._closed or monotonic() >= self._deadline or principal is not self._principal or assignment != self.assignment:
                raise ValueError('Inactive or mismatched assignment')
            if type(draft) is not str or not draft.strip() or len(draft.encode()) > 4096 or len(draft.split()) > 200:
                raise ValueError('Invalid draft')
            self._closed = True
            return {'status':'AWAITING_INDEPENDENT_REVIEW','request_id':assignment.request_id,
                    'draft':draft,'sha256':sha256(draft.encode()).hexdigest()}
