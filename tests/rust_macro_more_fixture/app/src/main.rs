fn main() {
    greet();
}

pub fn greet() {}

#[cfg(test)]
mod tests {
    use super::greet;

    #[test]
    fn plain_case() {
        greet();
    }

    // rstest / test_case expand at compile time; cg keeps one test node per function (#126).
    #[rstest]
    #[case(1)]
    #[case(2)]
    fn rstest_cases(#[case] _n: i32) {
        greet();
    }

    #[test_case(1)]
    #[test_case(2)]
    fn test_case_cases(_n: i32) {
        greet();
    }
}
