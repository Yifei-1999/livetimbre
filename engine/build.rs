fn main() {
    println!("cargo:rerun-if-changed=third_party/wrapper.cpp");
    println!("cargo:rerun-if-changed=third_party/wrapper.h");
    cc::Build::new()
        .cpp(true)
        .std("c++14")
        .file("third_party/wrapper.cpp")
        .include("third_party")
        .include("third_party/signalsmith-stretch")
        .compile("signalsmith-stretch");
}
