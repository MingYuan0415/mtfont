cmake_minimum_required(VERSION 3.16)
if(COMMAND idf_component_register)
    idf_component_register(
        SRCS "src/mtfont.c" "src/render.c" "ports/lvgl/font.c"
        INCLUDE_DIRS "include"
        REQUIRES lvgl__lvgl
        PRIV_REQUIRES esp_rom
    )
    # Limit duplication of the reader and rasterizer in release
    # images. Debug and size-optimized projects keep their chosen flags.
    if(CONFIG_COMPILER_OPTIMIZATION_PERF)
        target_compile_options(${COMPONENT_LIB} PRIVATE -Os)
    endif()
    return()
endif()

project(mtfont VERSION 0.4.0 LANGUAGES C)

option(MTFONT_HOST "Build the host encoder bridge, benchmark and raster tests" ON)
option(MTFONT_LVGL "Build the LVGL 9.6 font port" OFF)

set(MTFONT_SOURCES src/mtfont.c src/render.c)
add_library(mtfont STATIC ${MTFONT_SOURCES})
target_include_directories(mtfont PUBLIC include)
target_compile_features(mtfont PUBLIC c_std_11)
set_target_properties(mtfont PROPERTIES POSITION_INDEPENDENT_CODE ON)

include(CTest)
if(BUILD_TESTING)
    foreach(name raster curves)
        add_executable(test_${name} tests/test_${name}.c)
        target_link_libraries(test_${name} PRIVATE mtfont)
        add_test(NAME ${name} COMMAND test_${name})
    endforeach()
endif()

if(MTFONT_HOST)
    if(NOT TARGET Freetype::Freetype)
        find_package(Freetype 2.10 REQUIRED)
    endif()
    add_library(mtfont_host SHARED tools/host.c tools/fit.c tools/relax.c ${MTFONT_SOURCES})
    set_target_properties(mtfont_host PROPERTIES WINDOWS_EXPORT_ALL_SYMBOLS ON)
    target_include_directories(mtfont_host PRIVATE include)
    target_compile_features(mtfont_host PRIVATE c_std_11)
    target_link_libraries(mtfont_host PRIVATE Freetype::Freetype)
    if(NOT MSVC)
        target_link_libraries(mtfont_host PRIVATE m)
    endif()
    add_executable(mtfont_bench tools/bench.c)
    target_link_libraries(mtfont_bench PRIVATE mtfont)

    if(BUILD_TESTING)
        find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)
        add_test(NAME tools
            COMMAND ${CMAKE_COMMAND} -E env
                    "MTFONT_HOST_LIB=$<TARGET_FILE:mtfont_host>"
                    "MTFONT_BENCH=$<TARGET_FILE:mtfont_bench>"
                    ${Python3_EXECUTABLE} -B -m unittest discover -s tests
            WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
    endif()
endif()

if(MTFONT_LVGL)
    set(MTFONT_LVGL_SOURCE "" CACHE PATH "Optional local LVGL 9.6 source tree")
    if(MTFONT_LVGL_SOURCE AND NOT TARGET lvgl::lvgl)
        add_subdirectory("${MTFONT_LVGL_SOURCE}" lvgl EXCLUDE_FROM_ALL)
    elseif(NOT TARGET lvgl::lvgl)
        find_package(lvgl CONFIG REQUIRED)
    endif()
    add_library(mtfont_lvgl STATIC ports/lvgl/font.c)
    target_link_libraries(mtfont_lvgl PUBLIC mtfont lvgl::lvgl)
    if(MTFONT_HOST AND BUILD_TESTING)
        add_executable(test_lvgl tests/test_lvgl.c)
        target_link_libraries(test_lvgl PRIVATE mtfont_lvgl)
        add_test(NAME lvgl
            COMMAND ${CMAKE_COMMAND} -E env "PYTHONPATH=${CMAKE_CURRENT_SOURCE_DIR}"
                    ${Python3_EXECUTABLE} -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_lvgl.py"
                    $<TARGET_FILE:test_lvgl>)
    endif()
endif()
