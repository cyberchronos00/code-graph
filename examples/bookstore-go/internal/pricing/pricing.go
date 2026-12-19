package pricing

type Pricer interface {
	LineTotal(price, qty int) int
}

type Default struct{}

func (Default) LineTotal(price, qty int) int {
	return LineTotal(price, qty)
}

func LineTotal(price, qty int) int {
	return price * qty
}
