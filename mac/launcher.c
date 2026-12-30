// SPDX-License-Identifier: GPL-3.0-only
// Keep the bundle's process identity for macOS screen recording and accessibility.
#include <dlfcn.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <wchar.h>

int main(int argc, char **argv) {
    char exe[PATH_MAX], path[PATH_MAX], home[PATH_MAX];
    uint32_t n = sizeof exe;
    if (_NSGetExecutablePath(exe, &n) || !realpath(exe, path)) return 1;
    char *slash = strrchr(path, '/');
    if (!slash) return 1;
    *slash = 0;
    if (chdir(path) || chdir("../Resources") || !realpath("python", home)) return 1;
    unsetenv("__PYVENV_LAUNCHER__");
    unsetenv("PYTHONEXECUTABLE");
    if (!realpath("python/lib/tcl9.0", path) || setenv("TCL_LIBRARY",path,1)) return 1;
    if (!realpath("python/lib/tk9.0", path) || setenv("TK_LIBRARY",path,1)) return 1;
    if (!realpath("python/lib/libpython3.12.dylib", path)) return 1;
    void *lib = dlopen(path, RTLD_NOW | RTLD_GLOBAL);
    if (!lib) {
        fprintf(stderr, "Python runtime: %s\n", dlerror());
        return 1;
    }
    wchar_t *(*decode)(const char *,size_t *) = dlsym(lib,"Py_DecodeLocale");
    void (*set_home)(const wchar_t *) = dlsym(lib,"Py_SetPythonHome");
    int (*run)(int,char **) = dlsym(lib,"Py_BytesMain");
    if (!decode || !set_home || !run) return 1;
    wchar_t *root = decode(home,NULL);
    if (!root) return 1;
    set_home(root);
    if (!realpath("assistant/mac/bootstrap.py",path)) return 1;
    char *args[] = {exe,"-I","-B","-X","utf8",path,"--wechat",NULL,NULL};
    int count = 7;
    if (argc == 2 && !strcmp(argv[1],"--check-package")) args[count++] = argv[1];
    return run(count, args);
}
