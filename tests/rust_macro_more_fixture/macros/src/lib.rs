#[macro_export]
macro_rules! clitest {
    ($name:ident) => {
        #[test]
        fn $name() {
            let mut cmd = $crate::setup();
            cmd.run();
            Cmd::new().run();
        }
    };
}

pub struct Cmd;

impl Cmd {
    pub fn new() -> Cmd {
        Cmd
    }
    pub fn run(&mut self) {}
}

pub fn setup() -> Cmd {
    Cmd::new()
}
