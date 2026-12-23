from pydantic import BaseModel


class OrderCreated(BaseModel):
    sku: str
    qty: int


class OrderShipped(BaseModel):
    sku: str
